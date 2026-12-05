import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { makeSemanticEvidenceReader } from '../router/semantic-evidence.mjs';
import { makeRouterHandler } from '../router/handler.mjs';
import { makeBoundSemanticSearch } from '../router/semantic-transport.mjs';
import { makeShardHandler } from '../shard/handler.mjs';

const text = 'чай🍵 source';
const locator = {
  shard_id: 'chatgpt-0001', generation_id: 'a'.repeat(64), session_id: 'branch:1',
  message_id: 'm1', ordinal: 7, text_sha: createHash('sha256').update(text).digest('hex'),
};
const { text_sha, message_id, ordinal, ...identity } = locator;
function fixture() {
  const calls = [];
  const shard = makeShardHandler(async ({ values }) => {
    calls.push(values);
    const [generation, session, start, previous, offset, , cap] = values;
    assert.equal(generation, locator.generation_id);
    assert.equal(session, locator.session_id);
    assert.equal(start, ordinal);
    const chars = Array.from(text);
    const segment = chars.slice(offset, offset + cap).join('');
    const next = offset + Array.from(segment).length;
    const complete = next === chars.length;
    return {
      ...identity, provider: 'chatgpt', status: 'OK', session_title: 'Branch',
      session_coverage: 'PARTIAL_SESSION_SLICE',
      messages: [{ message_id, ordinal, role: 'user', search_class: 'dialogue',
        create_time: 12, text: segment, text_offset: offset, text_total_chars: chars.length,
        complete_message: complete }],
      has_more: !complete,
      next_position: complete ? null : { ordinal, message_id, offset: next },
    };
  }, { authToken: 'shard' });
  return { calls, fetchImpl: (_url, init) => shard.fetch(new Request('https://shard.test/session-read', init)) };
}

test('semantic callback reads complete pinned source through existing shard and browse route', async () => {
  const { calls, fetchImpl } = fixture();
  let evidence;
  const handler = makeRouterHandler({
    catalog: [{ ...identity, provider: 'chatgpt', state: 'READY', url: 'https://shard.test/search' }],
    authToken: 'router', shardAuthToken: 'shard', fetchImpl,
    semanticEvidenceLimits: { pageChars: 4, maxBytes: 100, maxPages: 3 },
    feedbackWriter: async () => ({}), semanticJournal: { admit: async () => {}, finish: async () => {} },
    semanticSearch: async (_, { readEvidence, requestRef }) => {
      evidence = await readEvidence(locator);
      return { status: 'FOUND', search_mode: 'semantic', request_ref: requestRef, feedback_required: true,
        coverage: 'COMPLETE_PROJECTION', currentness: 'UNKNOWN_WITHOUT_SOURCE_WATERMARK',
        verification_level: 'projection_consistency', evidence_status: 'UNADJUDICATED',
        candidate_count: 1, output_truncated: false, groups: [evidence] };
    },
  });
  for (let request = 0; request < 2; request++) {
    const result = await (await handler.fetch(new Request('https://router.test/mcp', {
      method: 'POST', headers: { authorization: 'Bearer router' },
      body: JSON.stringify({ id: 1, method: 'tools/call', params: { name: 'session_search',
        arguments: { query: 'example', search_mode: 'semantic' } } }),
    }))).json();
    assert.equal(result.result.isError, false);
  }
  assert.equal(evidence.text, text);
  assert.deepEqual(evidence.occurrence, { ...identity, ordinal, message_id, provider: 'chatgpt',
    session_title: 'Branch', session_coverage: 'PARTIAL_SESSION_SLICE',
    role: 'user', search_class: 'dialogue', create_time: 12 });
  assert.equal(calls.length, 6);
});

const complete = {
  ...identity, generation_binding: 'router_pinned_v1', status: 'OK', provider: 'chatgpt',
  session_title: 'Branch', session_coverage: 'PARTIAL_SESSION_SLICE', unavailable_shards: [],
  messages: [{ ordinal, message_id, text, text_offset: 0, text_total_chars: Array.from(text).length,
    complete_message: true, role: 'user', search_class: 'dialogue', create_time: 12 }],
  has_more: false, next_cursor: null,
};
test('rejects stale, mismatched and unavailable source without returning unverified evidence', async () => {
  for (const body of [
    { ...complete, generation_id: 'b'.repeat(64) },
    { ...complete, status: 'BLOCKED' },
    { ...complete, messages: [] },
    { ...complete, messages: [{ ...complete.messages[0], message_id: 'other' }] },
    { ...complete, messages: [{ ...complete.messages[0], text: 'not the indexed text' }] },
    { ...complete, messages: [{ ...complete.messages[0], text_offset: 1 }] },
  ]) {
    const read = makeSemanticEvidenceReader(async () => body);
    await assert.rejects(read(locator), /SEMANTIC_SOURCE_/);
  }
  await assert.rejects(makeSemanticEvidenceReader(async () => complete)({ ...locator, text_sha: 'b'.repeat(64) }), /SEMANTIC_SOURCE_DIGEST/);
});

test('bounds source materialization and refuses aborted work before dispatch', async () => {
  let calls = 0;
  const read = makeSemanticEvidenceReader(async () => { calls++; return complete; }, { maxBytes: 5 });
  await assert.rejects(read(locator), /SEMANTIC_SOURCE_BUDGET/);
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(read(locator, { signal: controller.signal }), /SEMANTIC_SOURCE_ABORTED/);
  assert.equal(calls, 1);
});

test('continues past earlier message at same ordinal and refuses non-advancing continuation', async () => {
  const earlier = { ...complete, has_more: true, next_cursor: 'next',
    messages: [{ ...complete.messages[0], message_id: 'm0', text: 'x', text_total_chars: 1 }] };
  const seen = [];
  const read = makeSemanticEvidenceReader(async input => {
    seen.push(input);
    return input.cursor ? complete : earlier;
  });
  assert.equal((await read(locator)).text, text);
  assert.equal(seen[1].cursor, 'next');
  await assert.rejects(makeSemanticEvidenceReader(async () => earlier)(locator), /SEMANTIC_SOURCE_CURSOR/);
});

test('semantic evidence reader cannot start after dispatch settles', async () => {
  for (const fail of [false, true]) {
    const { calls, fetchImpl } = fixture();
    let retained;
    const handler = makeRouterHandler({
      catalog: [{ ...identity, provider: 'chatgpt', state: 'READY', url: 'https://shard.test/search' }],
      authToken: 'router', shardAuthToken: 'shard', fetchImpl,
      feedbackWriter: async () => ({}), semanticJournal: { admit: async () => {}, finish: async () => {} },
      semanticSearch: async (_, { readEvidence, requestRef }) => {
        retained = readEvidence;
        if (fail) throw new Error('test failure');
        return { status: 'NO_SIGNAL', search_mode: 'semantic', request_ref: requestRef, feedback_required: true,
          coverage: 'COMPLETE_PROJECTION', currentness: 'UNKNOWN_WITHOUT_SOURCE_WATERMARK',
          verification_level: 'projection_consistency', evidence_status: 'UNADJUDICATED',
          candidate_count: 0, output_truncated: false, groups: [] };
      },
    });
    await handler.fetch(new Request('https://router.test/mcp', {
      method: 'POST', headers: { authorization: 'Bearer router' },
      body: JSON.stringify({ id: 1, method: 'tools/call', params: { name: 'session_search',
        arguments: { query: 'example', search_mode: 'semantic' } } }),
    }));
    await assert.rejects(retained(locator), /SEMANTIC_SOURCE_ABORTED/);
    assert.equal(calls.length, 0);
  }
});

test('rejects changed source metadata on a later page even with matching text digest', async () => {
  const chars = Array.from(text);
  const first = { ...complete, has_more: true, next_cursor: 'next',
    messages: [{ ...complete.messages[0], text: chars.slice(0, 4).join(''), complete_message: false }] };
  const last = { ...complete, messages: [{ ...complete.messages[0], text: chars.slice(4).join(''),
    text_offset: 4, role: 'assistant' }] };
  const read = makeSemanticEvidenceReader(async input => input.cursor ? last : first);
  await assert.rejects(read(locator), /SEMANTIC_SOURCE_METADATA/);
});

test('evidence page and byte budgets apply across all reads in a request', async () => {
  for (const limits of [{ maxPages: 1 }, { maxBytes: Buffer.byteLength(text) }]) {
    let calls = 0;
    const read = makeSemanticEvidenceReader(async () => { calls++; return complete; }, limits);
    assert.equal((await read(locator)).text, text);
    await assert.rejects(read(locator), /SEMANTIC_SOURCE_BUDGET/);
    assert.equal(calls, 1);
  }
});

test('one reader cannot dispatch concurrent pages and abort revokes in-flight evidence', async () => {
  const controller = new AbortController();
  let release;
  let calls = 0;
  const pending = new Promise(resolve => { release = resolve; });
  const read = makeSemanticEvidenceReader(async () => { calls++; return calls === 1 ? pending : complete; });
  const first = read(locator, { signal: controller.signal });
  const rejected = assert.rejects(first, /SEMANTIC_SOURCE_ABORTED/);
  try {
    await assert.rejects(read(locator), /SEMANTIC_SOURCE_BUSY/);
    assert.equal(calls, 1);
  } finally {
    controller.abort();
    release(complete);
    await rejected;
  }
});

test('router revokes a pending first page at terminal dispatch without starting another', async () => {
  const { calls, fetchImpl } = fixture();
  let release;
  let entered;
  const gate = new Promise(resolve => { release = resolve; });
  const started = new Promise(resolve => { entered = resolve; });
  let rejected;
  const handler = makeRouterHandler({
    catalog: [{ ...identity, provider: 'chatgpt', state: 'READY', url: 'https://shard.test/search' }],
    authToken: 'router', shardAuthToken: 'shard',
    fetchImpl: async (url, init) => {
      entered();
      await gate;
      return fetchImpl(url, init);
    },
    semanticEvidenceLimits: { pageChars: 4 },
    feedbackWriter: async () => ({}), semanticJournal: { admit: async () => {}, finish: async () => {} },
    semanticSearch: async (_, { readEvidence, requestRef }) => {
      rejected = assert.rejects(readEvidence(locator), /SEMANTIC_SOURCE_ABORTED/);
      await started;
      return { status: 'NO_SIGNAL', search_mode: 'semantic', request_ref: requestRef, feedback_required: true,
        coverage: 'COMPLETE_PROJECTION', currentness: 'UNKNOWN_WITHOUT_SOURCE_WATERMARK',
        verification_level: 'projection_consistency', evidence_status: 'UNADJUDICATED',
        candidate_count: 0, output_truncated: false, groups: [] };
    },
  });
  const result = await (await handler.fetch(new Request('https://router.test/mcp', {
    method: 'POST', headers: { authorization: 'Bearer router' },
    body: JSON.stringify({ id: 1, method: 'tools/call', params: { name: 'session_search',
      arguments: { query: 'example', search_mode: 'semantic' } } }),
  }))).json();
  release();
  await rejected;
  assert.equal(result.result.isError, false);
  assert.equal(calls.length, 1);
});

test('failed source read closes the request reader without retrying another candidate', async () => {
  for (const invalid of [{ ...complete, status: 'BLOCKED' },
    { ...complete, messages: [{ ...complete.messages[0], ordinal: ordinal + 1 }] }]) {
    let calls = 0;
    const read = makeSemanticEvidenceReader(async () => { calls++; return invalid; });
    await assert.rejects(read(locator), /SEMANTIC_SOURCE_(UNAVAILABLE|IDENTITY)/);
    await assert.rejects(read(locator), /SEMANTIC_SOURCE_CLOSED/);
    assert.equal(calls, 1);
  }
});

test('bound MaxSim transport uses actual pinned shard evidence and never backend text', async () => {
  const { calls, fetchImpl } = fixture();
  const catalog = [{ ...identity, provider: 'chatgpt', state: 'READY', url: 'https://shard.test/search' }];
  const rosterSha = 'c'.repeat(64);
  const semanticSearch = makeBoundSemanticSearch({
    endpoint: 'https://azure.test/v1/semantic-search', token: 'synthetic-token-not-for-production',
    rosterSha, catalog,
    fetchImpl: async (_, init) => Response.json({
      request_ref: JSON.parse(init.body).request_ref,
      roster_sha256: rosterSha, maxsim_generation: 'b'.repeat(64),
      neon_shards: [{ ...identity, provider: 'chatgpt', source_manifest_sha256: 'd'.repeat(64) }],
      distinct: 1, candidates: [{ text_sha, score: 0.9, winning_window: { start: 0, end: 4 },
        text: 'not source evidence', locators: [locator] }],
    }),
  });
  const handler = makeRouterHandler({
    catalog, authToken: 'router', shardAuthToken: 'shard', fetchImpl,
    semanticEvidenceLimits: { pageChars: 4 },
    feedbackWriter: async () => ({}), semanticJournal: { admit: async () => {}, finish: async () => {} },
    semanticSearch,
  });
  const result = await (await handler.fetch(new Request('https://router.test/mcp', {
    method: 'POST', headers: { authorization: 'Bearer router' },
    body: JSON.stringify({ id: 1, method: 'tools/call', params: { name: 'session_search',
      arguments: { query: 'example', search_mode: 'semantic' } } }),
  }))).json();
  assert.equal(result.result.isError, false);
  assert.equal(result.result.structuredContent.groups[0].text, text);
  assert.equal(result.result.structuredContent.groups[0].representative.generation_id, identity.generation_id);
  assert.equal(calls.length, 3);
});
