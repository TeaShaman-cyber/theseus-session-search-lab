// Fixed private semantic backend, configured only by the trusted runtime.
// The router owns the deadline; the caller's signal covers body consumption.
const MAX_RESPONSE_BYTES = 1048576 + 4096;
const REQUEST_REF = /^[0-9a-f]{32}$/;

export async function boundedResponse(response, maxBytes) {
  if (!response.ok || !response.headers.get('content-type')?.toLowerCase().startsWith('application/json')) {
    if (response.body) await response.body.cancel();
    throw new Error('SEMANTIC_HTTP_FAILED');
  }
  const length = response.headers.get('content-length');
  if (length !== null && (!/^\d+$/.test(length) || Number(length) > maxBytes)) {
    if (response.body) await response.body.cancel();
    throw new Error('SEMANTIC_RESPONSE_LIMIT');
  }
  if (!response.body) throw new Error('SEMANTIC_HTTP_FAILED');
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let bytes = 0;
  let raw = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      bytes += value.byteLength;
      if (bytes > maxBytes) throw new Error('SEMANTIC_RESPONSE_LIMIT');
      raw += decoder.decode(value, { stream: true });
    }
    raw += decoder.decode();
    return JSON.parse(raw);
  } catch (error) {
    await reader.cancel().catch(() => {});
    if (error?.message === 'SEMANTIC_RESPONSE_LIMIT') throw error;
    throw new Error('SEMANTIC_HTTP_FAILED');
  } finally {
    reader.releaseLock();
  }
}

export function makeSemanticSearch({ endpoint, token, fetchImpl = fetch, maxResponseBytes = MAX_RESPONSE_BYTES }) {
  let url;
  try {
    url = new URL(endpoint);
  } catch {
    throw new Error('SEMANTIC_ENDPOINT_INVALID');
  }
  const loopback = url.hostname === '127.0.0.1' || url.hostname === '[::1]';
  if (!(url.protocol === 'https:' || (url.protocol === 'http:' && loopback))
      || url.username || url.password || url.search || url.hash
      || url.pathname !== '/v1/semantic-search') throw new Error('SEMANTIC_ENDPOINT_INVALID');
  if (typeof token !== 'string' || !/^[!-~]{32,256}$/.test(token)) throw new Error('SEMANTIC_CREDENTIAL_INVALID');
  if (!Number.isSafeInteger(maxResponseBytes) || maxResponseBytes < 2 || maxResponseBytes > MAX_RESPONSE_BYTES) {
    throw new Error('SEMANTIC_RESPONSE_BUDGET_INVALID');
  }
  return async ({ query, limit }, { requestRef, signal }) => {
    if (typeof requestRef !== 'string' || !REQUEST_REF.test(requestRef) || !signal) {
      throw new Error('SEMANTIC_REQUEST_INVALID');
    }
    let response;
    try {
      response = await fetchImpl(url, {
        method: 'POST', redirect: 'error', signal,
        headers: { authorization: 'Bearer ' + token, 'content-type': 'application/json' },
        body: JSON.stringify({ query, limit, request_ref: requestRef }),
      });
    } catch {
      throw new Error('SEMANTIC_HTTP_FAILED');
    }
    return boundedResponse(response, maxResponseBytes);
  };
}

const SHA256 = /^[0-9a-f]{64}$/;
const isSha = value => typeof value === 'string' && SHA256.test(value);
function candidateRequire(ok, code) {
  if (!ok) throw new Error('SEMANTIC_CANDIDATE_' + code);
}

function checkBinding(body, catalog, rosterSha, requestRef, limit) {
  candidateRequire(body?.request_ref === requestRef && body.roster_sha256 === rosterSha
    && isSha(body.maxsim_generation) && Number.isSafeInteger(body.distinct)
    && body.distinct >= 0 && Array.isArray(body.candidates)
    && body.candidates.length === Math.min(limit, body.distinct)
    && Array.isArray(body.neon_shards) && body.neon_shards.length > 0, 'BINDING');
  const bound = new Map();
  for (const shard of body.neon_shards) {
    const matches = catalog.filter(row => row.shard_id === shard?.shard_id);
    candidateRequire(matches.length === 1 && matches[0].state === 'READY'
      && matches[0].provider === shard.provider && matches[0].generation_id === shard.generation_id
      && isSha(shard.generation_id) && isSha(shard.source_manifest_sha256)
      && !bound.has(shard.shard_id), 'STALE');
    bound.set(shard.shard_id, shard.generation_id);
  }
  return bound;
}

function checkCandidates(candidates, bound) {
  const keys = new Set();
  const occurrences = new Set();
  for (const candidate of candidates) {
    const window = candidate?.winning_window;
    candidateRequire(isSha(candidate?.text_sha) && !keys.has(candidate.text_sha)
      && Number.isFinite(candidate.score) && Number.isInteger(window?.start)
      && Number.isInteger(window?.end) && window.start >= 0 && window.end > window.start
      && Array.isArray(candidate.locators) && candidate.locators.length > 0, 'ROSTER');
    keys.add(candidate.text_sha);
    for (const locator of candidate.locators) {
      candidateRequire(locator?.text_sha === candidate.text_sha && bound.has(locator.shard_id)
        && bound.get(locator.shard_id) === locator.generation_id, 'LOCATOR');
      const identity = JSON.stringify([locator.shard_id, locator.session_id, locator.message_id]);
      candidateRequire(!occurrences.has(identity), 'DUPLICATE');
      occurrences.add(identity);
    }
  }
}

export async function materializeGroup(candidate, readEvidence) {
  const occurrences = [];
  let text = null;
  for (const locator of candidate.locators) {
    const result = await readEvidence(locator);
    candidateRequire(typeof result?.text === 'string'
      && (text === null || text === result.text), 'EVIDENCE');
    text = result.text;
    occurrences.push(result.occurrence);
  }
  return { text, representative: { ...occurrences[0], score: candidate.score },
    occurrences, occurrence_count: occurrences.length, winning_window: candidate.winning_window };
}

export function makeBoundSemanticSearch({ rosterSha, catalog, ...transport }) {
  return makeBoundCandidateSearch({ rosterSha, catalog, search: makeSemanticSearch(transport) });
}

export function makeBoundCandidateSearch({ rosterSha, catalog, search }) {
  candidateRequire(isSha(rosterSha) && typeof search === 'function'
    && Array.isArray(catalog) && catalog.length > 0, 'CONFIG');
  return async (input, context) => {
    const body = await search(input, context);
    const bound = checkBinding(body, catalog, rosterSha, context.requestRef, input.limit);
    checkCandidates(body.candidates, bound);
    const groups = [];
    let occurrenceCount = 0;
    for (const candidate of body.candidates) {
      occurrenceCount += candidate.locators.length;
      if (occurrenceCount > 256) break;
      const group = await materializeGroup(candidate, context.readEvidence);
      if (Buffer.byteLength(JSON.stringify([...groups, group]), 'utf8') > 262144) break;
      groups.push(group);
    }
    const truncated = groups.length !== body.candidates.length;
    return {
      status: groups.length ? 'FOUND' : (truncated ? 'TRUNCATED' : 'NO_SIGNAL'),
      request_ref: context.requestRef, search_mode: 'semantic', feedback_required: true,
      coverage: 'COMPLETE_PROJECTION', currentness: 'UNKNOWN_WITHOUT_SOURCE_WATERMARK',
      verification_level: 'projection_consistency', evidence_status: 'UNADJUDICATED',
      candidate_count: body.candidates.length, output_truncated: truncated, groups,
    };
  };
}
