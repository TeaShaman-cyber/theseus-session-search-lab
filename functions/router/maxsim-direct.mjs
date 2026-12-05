// Serving-only adapter: the Python operator owns immutable binding publication.
// No new model runtime or index writer. All network calls share the router deadline.
import { createHash } from 'node:crypto';
import { boundedResponse } from './semantic-transport.mjs';

const RECIPE = 'deepvk/USER2-small@23f65b34cf7632032061f5cc66c14714e6d4cee4:fp32:512:mean:l2:v1';
const WINDOW_RECIPE = RECIPE.replace(/:v1$/, ':full-windows:overlap32:v1');
const SHA = /^[0-9a-f]{64}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const GENERATION = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const MAX_BINDING = 1048576;
const MAX_RESPONSE = 4000000;
const MAX_WINDOWS = 256;
const PAGE = 128;

function check(ok, code) {
  if (!ok) throw new Error('MAXSIM_DIRECT_' + code);
}
const isSha = value => typeof value === 'string' && SHA.test(value);
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const keysAre = (value, names) => object(value) && Object.keys(value).length === names.length
  && names.every(name => Object.hasOwn(value, name));

// The qualified binding contains only JSON strings, safe integers, arrays and objects.
// All object keys in the schema are ASCII (fixed field names or SHA-256).
function stableJson(value, depth = 0) {
  check(depth <= 64, 'BINDING_JSON');
  if (value === null || typeof value === 'boolean' || typeof value === 'string'
      || Number.isSafeInteger(value)) return JSON.stringify(value);
  if (Array.isArray(value)) return '[' + value.map(v => stableJson(v, depth + 1)).join(',') + ']';
  check(object(value), 'BINDING_JSON');
  // Python canonical JSON uses code-point ordering, never locale collation.
  const keys = Object.keys(value).sort((a, b) => a < b ? -1 : a > b ? 1 : 0);
  check(keys.every(key => /^[\x20-\x7e]*$/.test(key)), 'BINDING_JSON');
  return '{' + keys.map(key => JSON.stringify(key) + ':' + stableJson(value[key], depth + 1)).join(',') + '}';
}

export function bindingDigest(value) {
  const raw = stableJson(value);
  check(Buffer.byteLength(raw, 'utf8') <= MAX_BINDING, 'BINDING_LIMIT');
  return createHash('sha256').update(raw).digest('hex');
}

function pointId(key) {
  // RFC UUIDv5 compatibility with the Python index writer only. SHA-1
  // is not used for trust: the binding, text and matrix digests are SHA-256.
  const bytes = createHash('sha1').update(Buffer.from('6ba7b8119dad11d180b400c04fd430c8', 'hex'))
    .update(WINDOW_RECIPE + '\0' + key).digest().subarray(0, 16);
  bytes[6] = (bytes[6] & 15) | 80;
  bytes[8] = (bytes[8] & 63) | 128;
  const h = bytes.toString('hex');
  return [h.slice(0, 8), h.slice(8, 12), h.slice(12, 16), h.slice(16, 20), h.slice(20)].join('-');
}

function windows(length) {
  check(Number.isSafeInteger(length) && length > 0, 'WINDOWS');
  const count = 1 + Math.ceil(Math.max(0, length - 505) / 473);
  check(count <= MAX_WINDOWS, 'WINDOWS');
  return count;
}

function readBinding(info, pin, rosterSha) {
  const binding = info?.config?.metadata?.['theseus_binding_' + pin];
  check(keysAre(binding, ['manifest', 'ready', 'roster']) && bindingDigest(binding) === pin, 'BINDING');
  const { manifest, ready, roster } = binding;
  // The externally pinned digest authenticates the exact previously qualified
  // manifest/READY/roster object, not a mutable Qdrant-provided hash.
  check(manifest?.recipe === WINDOW_RECIPE && isSha(manifest.generation)
    && isSha(manifest.manifest_sha) && ready?.status === 'READY'
    && ready.generation === manifest.generation && ready.manifest_sha === manifest.manifest_sha
    && roster?.status === 'BOUND' && roster.maxsim_generation === manifest.generation
    && roster.roster_sha256 === rosterSha && isSha(rosterSha)
    && roster.accepted_set_sha256 === manifest.source?.accepted_set_sha256
    && Array.isArray(manifest.rows) && manifest.source.distinct === manifest.rows.length
    && object(roster.by_text_sha) && Object.keys(roster.by_text_sha).length === manifest.rows.length
    && Array.isArray(roster.neon_shards) && roster.neon_shards.length > 0, 'BINDING');
  const expected = new Map();
  let occurrences = 0;
  let previous = '';
  for (const row of manifest.rows) {
    check(keysAre(row, ['text_sha', 'token_count', 'matrix_sha'])
      && isSha(row.text_sha) && isSha(row.matrix_sha) && row.text_sha > previous, 'BINDING');
    const locators = roster.by_text_sha[row.text_sha];
    check(Array.isArray(locators) && locators.length > 0, 'BINDING');
    occurrences += locators.length;
    expected.set(row.text_sha, { ...row, id: pointId(row.text_sha), windows: windows(row.token_count) });
    previous = row.text_sha;
  }
  check(occurrences === roster.occurrence_count && occurrences === manifest.source.occurrences, 'BINDING');
  return { manifest, roster, expected };
}

function checkCollection(info) {
  const p = info?.config?.params;
  check(p?.replication_factor === 1 && p.write_consistency_factor === 1
    && p.vectors?.size === 384 && p.vectors.distance === 'Dot'
    && [undefined, null, 'float32'].includes(p.vectors.datatype)
    && p.vectors.multivector_config?.comparator === 'max_sim'
    && info.payload_schema?.generations?.data_type === 'keyword', 'COLLECTION');
}

function checkedPoint(row, expected, generation) {
  const p = row?.payload;
  const e = expected.get(p?.text_sha);
  check(e && row.id === e.id && keysAre(p, ['recipe', 'text_sha', 'token_count', 'matrix_sha', 'generations'])
    && p.recipe === WINDOW_RECIPE && p.token_count === e.token_count && p.matrix_sha === e.matrix_sha
    && Array.isArray(p.generations) && p.generations.length <= 64
    && p.generations.every(g => typeof g === 'string' && GENERATION.test(g))
    && new Set(p.generations).size === p.generations.length && p.generations.includes(generation), 'POINT');
  return e;
}

async function verifyMembership(request, expected, generation, filter) {
  const seen = new Set();
  const offsets = new Set();
  let offset = null;
  do {
    const page = await request('/points/scroll?consistency=all', {
      filter, limit: PAGE, with_payload: true, with_vector: false, ...(offset === null ? {} : { offset }),
    });
    check(keysAre(page, ['points', 'next_page_offset']) && Array.isArray(page.points)
      && page.points.length <= PAGE, 'MEMBERSHIP');
    for (const row of page.points) {
      const e = checkedPoint(row, expected, generation);
      check(!seen.has(e.text_sha), 'MEMBERSHIP');
      seen.add(e.text_sha);
    }
    offset = page.next_page_offset;
    if (offset !== null) {
      check(typeof offset === 'string' && UUID.test(offset) && !offsets.has(offset)
        && page.points.length > 0 && seen.size <= expected.size, 'MEMBERSHIP');
      offsets.add(offset);
    }
  } while (offset !== null);
  check(seen.size === expected.size, 'MEMBERSHIP');
}

function fp32(values) {
  check(Array.isArray(values) && values.length === 384 && values.every(Number.isFinite)
    && Math.abs(Math.hypot(...values) - 1) < .001, 'VECTOR');
  const vector = values.map(Math.fround);
  check(vector.every(Number.isFinite), 'VECTOR');
  return vector;
}

// Compensated sum of FP32 products; compare against Qdrant with the existing
// Python tolerance of 1e-5. Earliest equal maximum wins, as in verify_hit.
function dot(a, b) {
  let sum = 0;
  let correction = 0;
  for (let i = 0; i < 384; i++) {
    const product = a[i] * b[i];
    const next = sum + product;
    correction += Math.abs(sum) >= Math.abs(product) ? (sum - next) + product : (product - next) + sum;
    sum = next;
  }
  return sum + correction;
}

function verifyHit(row, selected, e, query, generation, expected, roster) {
  checkedPoint(row, expected, generation);
  check(stableJson(row.payload) === stableJson(selected.payload)
    && Array.isArray(row.vector) && row.vector.length === e.windows, 'READBACK');
  const hash = createHash('sha256');
  let score = -Infinity;
  let best = 0;
  for (const [i, values] of row.vector.entries()) {
    const v = fp32(values);
    const raw = Buffer.alloc(1536);
    v.forEach((value, j) => { raw.writeFloatLE(value, j * 4); });
    hash.update(raw);
    const s = dot(query, v);
    if (s > score) {
      score = s;
      best = i;
    }
  }
  check(hash.digest('hex') === e.matrix_sha, 'MATRIX_DIGEST');
  check(Math.abs(score - selected.score) <= 1e-5, 'SCORE');
  const start = best * 473;
  return { text_sha: e.text_sha, score, winning_window: { start, end: Math.min(start + 505, e.token_count) },
    locators: roster.by_text_sha[e.text_sha] };
}

function endpoint(value, path) {
  let url;
  try { url = new URL(value); } catch { throw new Error('MAXSIM_DIRECT_CONFIG'); }
  check(url.protocol === 'https:' && !url.username && !url.password && !url.search && !url.hash
    && path.test(url.pathname), 'CONFIG');
  return url.href;
}

export function makeDirectCandidates({ embeddingEndpoint, embeddingToken, collectionUrl, readKey,
  bindingSha, rosterSha, fetchImpl = fetch }) {
  const embed = endpoint(embeddingEndpoint, /^\/v1\/embeddings$/);
  const collection = endpoint(collectionUrl, /^\/collections\/[A-Za-z0-9][A-Za-z0-9._-]{0,254}$/);
  check(typeof embeddingToken === 'string' && /^[!-~]{32,256}$/.test(embeddingToken)
    && typeof readKey === 'string' && /^[!-~]{1,512}$/.test(readKey)
    && isSha(bindingSha) && isSha(rosterSha), 'CONFIG');

  return async ({ query, limit }, { requestRef, signal }) => {
    check(typeof query === 'string' && query.trim() && query.length <= 8192
      && Number.isSafeInteger(limit) && limit >= 1 && limit <= 50
      && typeof requestRef === 'string' && /^[0-9a-f]{32}$/.test(requestRef) && signal, 'REQUEST');
    async function read(url, headers, body) {
      check(!signal.aborted, 'ABORTED');
      try {
        const response = await fetchImpl(url, { method: body === undefined ? 'GET' : 'POST',
          redirect: 'error', signal, headers: { ...headers, ...(body === undefined ? {} : { 'content-type': 'application/json' }) },
          ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
        const value = await boundedResponse(response, MAX_RESPONSE);
        check(!signal.aborted, 'ABORTED');
        return value;
      } catch {
        throw new Error('MAXSIM_DIRECT_HTTP');
      }
    }
    async function request(path, body) {
      const reply = await read(collection + path, { 'api-key': readKey }, body);
      check(reply?.status === 'ok' && Object.hasOwn(reply, 'result'), 'QDRANT');
      return reply.result;
    }
    const info = await request('');
    checkCollection(info);
    const { manifest, roster, expected } = readBinding(info, bindingSha, rosterSha);
    const generation = manifest.generation;
    const filter = { must: [{ key: 'generations', match: { value: generation } }] };
    await verifyMembership(request, expected, generation, filter);
    const candidates = [];
    if (expected.size > 0) {
      const response = await read(embed, { authorization: 'Bearer ' + embeddingToken }, { recipe: RECIPE, kind: 'query', texts: [query] });
      check(keysAre(response, ['recipe', 'vectors']) && response.recipe === RECIPE
        && Array.isArray(response.vectors) && response.vectors.length === 1, 'ENCODER');
      const vector = fp32(response.vectors[0]);
      const ranked = await request('/points/query?consistency=all', {
        query: [vector], filter, limit, params: { exact: true, quantization: { ignore: true } },
        with_payload: true, with_vector: false,
      });
      check(Array.isArray(ranked?.points) && ranked.points.length === Math.min(limit, expected.size), 'RANK');
      const selected = new Map();
      let previous = Infinity;
      for (const row of ranked.points) {
        const e = checkedPoint(row, expected, generation);
        check(!selected.has(e.id) && Number.isFinite(row.score) && row.score <= previous && row.vector == null, 'RANK');
        selected.set(e.id, row);
        previous = row.score;
      }
      // Fetch selected matrices in rank order, capped by the Python window budget.
      let batch = [];
      let weight = 0;
      async function flush() {
        const rows = await request('/points?consistency=all', { ids: batch, with_vector: true, with_payload: true });
        check(Array.isArray(rows) && rows.length === batch.length, 'READBACK');
        const byId = new Map(rows.map(row => [row?.id, row]));
        check(byId.size === batch.length && batch.every(id => byId.has(id)), 'READBACK');
        for (const id of batch) {
          const selectedRow = selected.get(id);
          const e = expected.get(selectedRow.payload.text_sha);
          candidates.push(verifyHit(byId.get(id), selectedRow, e, vector, generation, expected, roster));
        }
        batch = [];
        weight = 0;
      }
      for (const [id, row] of selected) {
        const count = expected.get(row.payload.text_sha).windows;
        if (batch.length > 0 && weight + count > MAX_WINDOWS) await flush();
        batch.push(id);
        weight += count;
      }
      if (batch.length > 0) await flush();
    }
    return { request_ref: requestRef, roster_sha256: roster.roster_sha256, maxsim_generation: generation,
      neon_shards: roster.neon_shards, distinct: expected.size, candidates };
  };
}
