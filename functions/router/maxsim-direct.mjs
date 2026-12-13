// Serving-only adapter: the Python operator owns generation qualification.
// No new model runtime or index writer. All network calls share the router deadline.
import { createHash } from 'node:crypto';
import { boundedResponse } from './semantic-transport.mjs';

const RECIPE = 'deepvk/USER2-small@23f65b34cf7632032061f5cc66c14714e6d4cee4:fp32:512:mean:l2:v1';
const WINDOW_RECIPE = RECIPE.replace(/:v1$/, ':full-windows:overlap32:v1');
const SHA = /^[0-9a-f]{64}$/;
const GENERATION = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const MAX_RESPONSE = 4000000;
const MAX_WINDOWS = 256;

function check(ok, code) {
  if (!ok) throw new Error('MAXSIM_DIRECT_' + code);
}
const isSha = value => typeof value === 'string' && SHA.test(value);
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const keysAre = (value, names) => object(value) && Object.keys(value).length === names.length
  && names.every(name => Object.hasOwn(value, name));

function pointId(key) {
  // RFC UUIDv5 compatibility with the Python index writer only. SHA-1
  // is not used for trust: text and matrix digests are SHA-256.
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

function qualifiedShards(ready, catalog) {
  check(keysAre(ready, ['status', 'generation', 'distinct', 'coverage', 'shards'])
    && ready.status === 'READY' && isSha(ready.generation)
    && Number.isSafeInteger(ready.distinct) && ready.distinct >= 0
    && ['COMPLETE_PROJECTION', 'PARTIAL_PROJECTION'].includes(ready.coverage)
    && Array.isArray(ready.shards) && ready.shards.length > 0
    && Array.isArray(catalog), 'CONFIG');
  const ids = new Set();
  const shards = ready.shards.map(pin => {
    check(keysAre(pin, ['shard_id', 'generation_id']) && isSha(pin.generation_id)
      && !ids.has(pin.shard_id), 'CONFIG');
    const matches = catalog.filter(row => row.shard_id === pin.shard_id);
    check(matches.length === 1 && matches[0].state === 'READY'
      && matches[0].generation_id === pin.generation_id, 'STALE');
    ids.add(pin.shard_id);
    const shard = matches[0];
    const searchUrl = endpoint(shard.url, /\/search$/);
    return { ...shard, lookupUrl: searchUrl.replace(/\/search$/, '/text-lookup') };
  });
  check(ready.coverage !== 'COMPLETE_PROJECTION' || shards.length === catalog.length, 'COVERAGE');
  return shards;
}

function checkedPoint(row, generation) {
  const p = row?.payload;
  check(keysAre(p, ['recipe', 'text_sha', 'token_count', 'matrix_sha', 'generations'])
    && p.recipe === WINDOW_RECIPE && isSha(p.text_sha) && isSha(p.matrix_sha)
    && row.id === pointId(p.text_sha)
    && Array.isArray(p.generations) && p.generations.length <= 64
    && p.generations.every(g => typeof g === 'string' && GENERATION.test(g))
    && new Set(p.generations).size === p.generations.length && p.generations.includes(generation), 'POINT');
  return { id: row.id, text_sha: p.text_sha, token_count: p.token_count, matrix_sha: p.matrix_sha,
    windows: windows(p.token_count) };
}

const OCCURRENCE_KEYS = ['shard_id', 'generation_id', 'session_id', 'message_id', 'ordinal',
  'provider', 'session_title', 'session_coverage', 'role', 'search_class', 'create_time'];
const boundedString = (value, max) => typeof value === 'string' && value.length > 0 && value.length <= max;

function verifyOccurrence(value, shard, seen, maxIdLength) {
  check(keysAre(value, OCCURRENCE_KEYS) && value.shard_id === shard.shard_id
    && value.generation_id === shard.generation_id && value.provider === shard.provider
    && boundedString(value.session_id, maxIdLength) && boundedString(value.message_id, maxIdLength)
    && Number.isInteger(value.ordinal) && value.ordinal >= 0 && value.ordinal <= 2147483647
    && boundedString(value.provider, 128) && boundedString(value.session_coverage, 128)
    && (value.session_title === null || typeof value.session_title === 'string')
    && boundedString(value.role, 128) && ['dialogue', 'evidence'].includes(value.search_class)
    && (value.create_time === null || Number.isFinite(value.create_time)), 'SOURCE');
  const identity = JSON.stringify([value.shard_id, value.session_id, value.message_id]);
  check(!seen.has(identity), 'SOURCE');
  seen.add(identity);
}

export function mergeSourceReply(results, hashes, shard, body, seen, {maxIdLength=512}={}) {
  check(body?.status === 'OK' && body.generation_binding === 'router_pinned_v1'
    && body.shard_id === shard.shard_id && body.provider === shard.provider
    && body.generation_id === shard.generation_id && keysAre(body.counts, hashes)
    && Array.isArray(body.groups) && body.groups.length <= hashes.length, 'SOURCE');
  const nonempty = [];
  for (const key of hashes) {
    const count = body.counts[key];
    check(Number.isSafeInteger(count) && count >= 0, 'SOURCE');
    results.get(key).count += count;
    check(Number.isSafeInteger(results.get(key).count), 'SOURCE');
    if (count > 0) nonempty.push(key);
  }
  check(body.groups.length <= nonempty.length
    && body.truncated === (body.groups.length < nonempty.length)
    && Buffer.byteLength(JSON.stringify(body.groups), 'utf8') <= 262144, 'SOURCE');
  let returned = 0;
  for (const [i, group] of body.groups.entries()) {
    const key = nonempty[i];
    check(keysAre(group, ['text_sha', 'text', 'occurrences']) && group.text_sha === key
      && typeof group.text === 'string' && createHash('sha256').update(group.text, 'utf8').digest('hex') === key
      && Array.isArray(group.occurrences) && group.occurrences.length === body.counts[key], 'SOURCE');
    returned += group.occurrences.length;
    check(returned <= 256, 'SOURCE');
    const result = results.get(key);
    check(result.text === null || result.text === group.text, 'SOURCE');
    result.text = group.text;
    for (const value of group.occurrences) {
      verifyOccurrence(value, shard, seen, maxIdLength);
      result.occurrences.push(value);
    }
  }
}

async function resolveSources(read, shards, hashes, token, traceHeaders) {
  const results = new Map(hashes.map(key => [key, { count: 0, text: null, occurrences: [] }]));
  const replies = await Promise.all(shards.map(async shard => ({
    shard,
    body: await read(shard.lookupUrl, { ...traceHeaders, authorization: 'Bearer ' + token },
      { generation_id: shard.generation_id, text_hashes: hashes, limit: 256 }),
  })));
  const seen = new Set();
  for (const {shard, body} of replies) mergeSourceReply(results, hashes, shard, body, seen);
  for (const result of results.values()) check(result.count > 0, 'SOURCE_MISSING');
  return results;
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

function verifyHit(row, selected, e, query, generation) {
  const observed = checkedPoint(row, generation);
  check(observed.id === e.id && observed.matrix_sha === e.matrix_sha
    && observed.token_count === e.token_count && observed.text_sha === e.text_sha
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
  return { text_sha: e.text_sha, score, winning_window: { start, end: Math.min(start + 505, e.token_count) } };
}

function endpoint(value, path) {
  let url;
  try { url = new URL(value); } catch { throw new Error('MAXSIM_DIRECT_CONFIG'); }
  check(url.protocol === 'https:' && !url.username && !url.password && !url.search && !url.hash
    && path.test(url.pathname), 'CONFIG');
  return url.href;
}

async function readSelectedMatrices(request, selected, vector, generation, candidates) {
  // Fetch selected matrices in rank order, capped by the Python window budget.
  let batch = [];
  let weight = 0;
  async function flush() {
    const rows = await request('/points?consistency=all', { ids: batch, with_vector: true, with_payload: true });
    check(Array.isArray(rows) && rows.length === batch.length, 'READBACK');
    const byId = new Map(rows.map(row => [row?.id, row]));
    check(byId.size === batch.length && batch.every(id => byId.has(id)), 'READBACK');
    for (const id of batch) {
      const {row, identity} = selected.get(id);
      candidates.push(verifyHit(byId.get(id), row, identity, vector, generation));
    }
    batch = [];
    weight = 0;
  }
  for (const [id, value] of selected) {
    const count = value.identity.windows;
    if (batch.length > 0 && weight + count > MAX_WINDOWS) await flush();
    batch.push(id);
    weight += count;
  }
  if (batch.length > 0) await flush();
}

async function rankCandidates(read, request, withPhase, { embed, embeddingToken, generation, distinct, query, limit }) {
  const filter = { must: [{ key: 'generations', match: { value: generation } }] };
  const candidates = [];
  if (distinct === 0) return candidates;
  const vector = await withPhase('embedding', async traceHeaders => {
    const response = await read(embed, { ...traceHeaders, authorization: 'Bearer ' + embeddingToken },
      { recipe: RECIPE, kind: 'query', texts: [query] });
    check(keysAre(response, ['recipe', 'vectors']) && response.recipe === RECIPE
      && Array.isArray(response.vectors) && response.vectors.length === 1, 'ENCODER');
    return fp32(response.vectors[0]);
  });
  const selected = await withPhase('rank', async () => {
    const ranked = await request('/points/query?consistency=all', {
      query: [vector], filter, limit, params: { exact: true, quantization: { ignore: true } },
      with_payload: true, with_vector: false,
    });
    check(Array.isArray(ranked?.points) && ranked.points.length === Math.min(limit, distinct), 'RANK');
    const points = new Map();
    let previous = Infinity;
    for (const row of ranked.points) {
      const e = checkedPoint(row, generation);
      check(!points.has(e.id) && Number.isFinite(row.score) && row.score <= previous && row.vector == null, 'RANK');
      points.set(e.id, {row, identity: e});
      previous = row.score;
    }
    return points;
  });
  await withPhase('matrix_readback', () => readSelectedMatrices(request, selected, vector, generation, candidates));
  return candidates;
}


export function makeDirectSearch({ embeddingEndpoint, embeddingToken, collectionUrl, readKey,
  ready, catalog, shardAuthToken, fetchImpl = fetch }) {
  const embed = endpoint(embeddingEndpoint, /^\/v1\/embeddings$/);
  const collection = endpoint(collectionUrl, /^\/collections\/[A-Za-z0-9][A-Za-z0-9._-]{0,254}$/);
  check(typeof embeddingToken === 'string' && /^[!-~]{32,256}$/.test(embeddingToken)
    && typeof readKey === 'string' && /^[!-~]{1,512}$/.test(readKey)
    && typeof shardAuthToken === 'string' && /^[!-~]{1,512}$/.test(shardAuthToken), 'CONFIG');
  const shards = qualifiedShards(ready, catalog);
  const {generation, distinct, coverage} = ready;

  return async ({ query, limit }, { requestRef, signal, withPhase = (_phase, execute) => execute({}) }) => {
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
    const candidates = await rankCandidates(read, request, withPhase, {
      embed, embeddingToken, generation, distinct, query, limit,
    });
    const groups = [];
    let occurrenceCount = 0;
    if (candidates.length) {
      const sources = await withPhase('source_lookup', traceHeaders =>
        resolveSources(read, shards, candidates.map(c => c.text_sha), shardAuthToken, traceHeaders));
      for (const candidate of candidates) {
        const source = sources.get(candidate.text_sha);
        occurrenceCount += source.count;
        if (occurrenceCount > 256 || source.occurrences.length !== source.count) break;
        const group = { text: source.text, representative: { ...source.occurrences[0], score: candidate.score },
          occurrences: source.occurrences, occurrence_count: source.count, winning_window: candidate.winning_window };
        if (Buffer.byteLength(JSON.stringify([...groups, group]), 'utf8') > 262144) break;
        groups.push(group);
      }
    }
    const truncated = groups.length !== candidates.length;
    return {
      status: groups.length ? 'FOUND' : (truncated ? 'TRUNCATED' : 'NO_SIGNAL'),
      request_ref: requestRef, search_mode: 'semantic', feedback_required: true,
      coverage, indexed_distinct: distinct,
      source_shards: shards.map(({shard_id,generation_id}) => ({shard_id,generation_id})),
      currentness: 'UNKNOWN_WITHOUT_SOURCE_WATERMARK', verification_level: 'projection_consistency',
      evidence_status: 'UNADJUDICATED', candidate_count: candidates.length, output_truncated: truncated, groups,
    };
  };
}
