import test from 'node:test';
import assert from 'node:assert/strict';
import { handleMcpRequest } from '../router/core.mjs';

const input = { query: ' example ', search_mode: 'semantic', limit: 3 };
const call = args => ({ id: 1, method: 'tools/call', params: { name: 'session_search', arguments: args } });
const list = { id: 1, method: 'tools/list' };
const fail = () => assert.fail('unexpected dispatch');
const feedback = async () => ({ status: 'RECORDED' });
const empty = { status: 'NO_SIGNAL', coverage: 'COMPLETE_PROJECTION', currentness: 'UNKNOWN_WITHOUT_SOURCE_WATERMARK', verification_level: 'projection_consistency', evidence_status: 'UNADJUDICATED', candidate_count: 0, output_truncated: false, groups: [], request_ref: 'a'.repeat(32), search_mode: 'semantic', feedback_required: true };
const dispatch = (req, semantic, writer = feedback, lexical = fail) => handleMcpRequest(req, lexical, writer, null, null, null, semantic);

test('semantic mode advertised only with both backend and feedback', async () => {
  for (const [backend, writer, expected] of [[fail, feedback, true], [null, feedback, false], [fail, null, false]]) {
    const result = await dispatch(list, backend, writer);
    const tool = result.result.tools[0];
    assert.equal(tool.name, 'session_search');
    assert.equal(tool.inputSchema.properties.search_mode.default, 'strict');
    assert.equal(tool.inputSchema.properties.search_mode.enum.includes('semantic'), expected);
    if (!expected) assert.equal((await dispatch(call(input), backend, writer)).result.isError, true);
  }
});

test('semantic dispatch preserves backend receipt without lexical fallback', async () => {
  const result = await dispatch(call(input), async args => {
    assert.deepEqual(args, { query: 'example', limit: 3 });
    return empty;
  });
  assert.deepEqual(result.result.structuredContent, empty);
  assert.equal(result.result.isError, false);
});

test('legacy default still dispatches lexical only', async () => {
  const result = await dispatch(call({ query: 'test' }), fail, feedback, args => ({ mode: args.search_mode }));
  assert.deepEqual(result.result.structuredContent, { mode: 'strict' });
});

test('unsupported semantic constraints fail before execution', async () => {
  let calls = 0;
  const backend = () => { calls += 1; return empty; };
  for (const [extra, expected] of [
    [{ provider: 'chatgpt' }, 'SEMANTIC_FILTER_UNSUPPORTED'],
    [{ scopes: ['dialogue'] }, 'SEMANTIC_FILTER_UNSUPPORTED'],
    [{ from_time: 0 }, 'SEMANTIC_FILTER_UNSUPPORTED'],
    [{ session_id: 'a' }, 'SEMANTIC_FILTER_UNSUPPORTED'],
    [{ limit: 21 }, 'LIMIT_OUT_OF_BOUNDS'],
    [{ query: '' }, 'QUERY_OUT_OF_BOUNDS'],
    [{ grouping: true }, 'SEMANTIC_FILTER_UNSUPPORTED'],
  ]) {
    const result = await dispatch(call({ ...input, ...extra }), backend);
    assert.equal(result.result.isError, true);
    assert.equal(result.result.content[0].text, expected);
  }
  assert.equal(calls, 0);
});

test('malformed semantic receipts and backend errors fail closed', async () => {
  for (const change of [{ request_ref: 'bad' }, { feedback_required: false }, { status: 'FOUND' }, { candidate_count: 1 }, { coverage: 'COMPLETE_HISTORY' }, { output_truncated: true }]) {
    const result = await dispatch(call(input), () => ({ ...empty, ...change }));
    assert.equal(result.result.isError, true);
  }
  const result = await dispatch(call(input), () => { throw new Error('private diagnostic'); });
  assert.equal(result.result.isError, true);
  assert.equal(result.result.content[0].text, 'SEMANTIC_BACKEND_UNAVAILABLE');
});

const testJournal = () => ({ admit: async () => {}, finish: async () => {} });

test('authenticated router exposes semantic callback and correlates the request', async () => {
  const { makeRouterHandler } = await import('../router/handler.mjs');
  let calls = 0;
  const handler = makeRouterHandler({ catalog: [], authToken: 'test-router', shardAuthToken: 'test-shard', feedbackWriter: feedback, semanticJournal: testJournal(),
    semanticSearch: async (args, { requestRef, signal }) => {
      calls += 1;
      assert.deepEqual(args, { query: 'example', limit: 3 });
      assert.equal(signal.aborted, false);
      return { ...empty, request_ref: requestRef };
    } });
  const request = (body, auth = true) => new Request('https://router.test/mcp', { method: 'POST', headers: auth ? { authorization: 'Bearer test-router' } : {}, body: JSON.stringify(body) });
  assert.equal((await handler.fetch(request(call(input), false))).status, 401);
  assert.equal(calls, 0);
  const tools = await (await handler.fetch(request(list))).json();
  assert.ok(tools.result.tools[0].inputSchema.properties.search_mode.enum.includes('semantic'));
  const result = await (await handler.fetch(request(call(input)))).json();
  assert.equal(result.result.isError, false);
  assert.match(result.result.structuredContent.request_ref, /^[0-9a-f]{32}$/);
  assert.equal(calls, 1);
});

test('router refuses mismatched correlation and bounds stalled semantic callback without retry', async () => {
  const { makeRouterHandler } = await import('../router/handler.mjs');
  for (const stall of [false, true]) {
    let calls = 0;
    let seenSignal;
    const handler = makeRouterHandler({ catalog: [], authToken: 'test-router', shardAuthToken: 'test-shard', feedbackWriter: feedback, semanticJournal: testJournal(), semanticTimeoutMs: 20,
      semanticSearch: async (_, { signal }) => {
        calls += 1; seenSignal = signal;
        if (stall) return new Promise(() => {});
        return empty;
      } });
    const req = new Request('https://router.test/mcp', { method: 'POST', headers: { authorization: 'Bearer test-router' }, body: JSON.stringify(call(input)) });
    const result = await (await handler.fetch(req)).json();
    assert.equal(result.result.isError, true);
    assert.equal(result.result.content[0].text, 'SEMANTIC_BACKEND_UNAVAILABLE');
    assert.equal(calls, 1);
    if (stall) assert.equal(seenSignal.aborted, true);
  }
});

test('terminal semantic results support the existing feedback tool with the same request reference', async () => {
  const { makeRouterHandler } = await import('../router/handler.mjs');
  const group = { text: 'synthetic', representative: { score: 0.5 }, occurrence_count: 1, occurrences: [{ session_id: 's', ordinal: 1 }], winning_window: { start: 0, end: 1 } };
  for (const payload of [empty, { ...empty, status: 'FOUND', candidate_count: 1, groups: [group] }, { ...empty, status: 'TRUNCATED', candidate_count: 1, output_truncated: true }]) {
    let ref;
    const received = [];
    const handler = makeRouterHandler({ catalog: [], authToken: 'test-router', shardAuthToken: 'test-shard',
      semanticJournal: testJournal(),
      feedbackWriter: async value => { received.push(value); return { status: 'RECORDED', feedback_ref: 'b'.repeat(32) }; },
      semanticSearch: async (_, { requestRef }) => { ref = requestRef; return { ...payload, request_ref: ref }; },
    });
    const invoke = async body => (await handler.fetch(new Request('https://router.test/mcp', { method: 'POST', headers: { authorization: 'Bearer test-router' }, body: JSON.stringify(body) }))).json();
    const result = await invoke(call(input));
    assert.deepEqual(result.result.structuredContent, { ...payload, request_ref: ref });
    const feedbackArgs = { baseline_request_ref: ref, failure_class: 'unknown', operator: { name: 'semantic_pilot_assessment', version: 'v1' }, outcome: 'unknown', notes: 'usefulness: unknown' };
    const ack = await invoke({ id: 2, method: 'tools/call', params: { name: 'session_feedback', arguments: feedbackArgs } });
    assert.equal(ack.result.structuredContent.status, 'RECORDED');
    assert.deepEqual(received, [{ ...feedbackArgs, result_request_ref: null }]);
  }
});

test('pilot admission is configurable without broadening lexical validation', async () => {
  const { makeRouterHandler } = await import('../router/handler.mjs');
  const seen = [];
  const handler = makeRouterHandler({ catalog: [], authToken: 'test-router', shardAuthToken: 'test-shard', feedbackWriter: feedback,
    semanticJournal: testJournal(),
    semanticLimits: { maxQueryChars: 1024, maxResults: 40 },
    semanticSearch: async (args, { requestRef }) => { seen.push(args); return { ...empty, request_ref: requestRef }; },
  });
  const invoke = async body => (await handler.fetch(new Request('https://router.test/mcp', { method: 'POST', headers: { authorization: 'Bearer test-router' }, body: JSON.stringify(body) }))).json();
  const tools = await invoke(list);
  assert.equal(tools.result.tools[0].inputSchema.properties.query.maxLength, 1024);
  assert.match(tools.result.tools[0].description, /1–40/);
  const args = { query: 'x'.repeat(800), search_mode: 'semantic', limit: 35 };
  assert.equal((await invoke(call(args))).result.isError, false);
  assert.deepEqual(seen, [{ query: args.query, limit: 35 }]);
  for (const bad of [{ ...args, limit: 41 }, { ...args, query: 'x'.repeat(1025) }, { ...args, search_mode: 'strict' }]) {
    assert.equal((await invoke(call(bad))).result.isError, true);
  }
  assert.equal(seen.length, 1);
});

test('pilot configuration must stay inside current implementation ceilings', async () => {
  const { makeRouterHandler } = await import('../router/handler.mjs');
  for (const limits of [{ maxQueryChars: 8193, maxResults: 20 }, { maxQueryChars: 512, maxResults: 51 }, { maxQueryChars: 0, maxResults: 20 }, { maxQueryChars: 512, maxResults: 1.5 }]) {
    assert.throws(() => makeRouterHandler({ catalog: [], authToken: 'test-router', shardAuthToken: 'test-shard', semanticLimits: limits }), /SEMANTIC_LIMITS_INVALID/);
  }
});

test('accounted semantic result commits before reply and no journal means no mode', async () => {
  const { makeRouterHandler } = await import('../router/handler.mjs');
  const rows = new Map();
  let calls = 0;
  const opts = { catalog: [], authToken: 'test-router', shardAuthToken: 'test-shard', feedbackWriter: feedback,
    semanticSearch: async (_, { requestRef }) => {
      calls += 1;
      assert.equal(rows.get(requestRef), 'ADMITTED');
      return { ...empty, request_ref: requestRef };
    } };
  const invoke = async (handler, body) => (await handler.fetch(new Request('https://router.test/mcp', { method: 'POST', headers: { authorization: 'Bearer test-router' }, body: JSON.stringify(body) }))).json();
  const absent = makeRouterHandler(opts);
  assert.equal((await invoke(absent, list)).result.tools[0].inputSchema.properties.search_mode.enum.includes('semantic'), false);
  assert.equal((await invoke(absent, call(input))).result.isError, true);
  const handler = makeRouterHandler({ ...opts, semanticJournal: {
    admit: async ref => { rows.set(ref, 'ADMITTED'); },
    finish: async (ref, status) => { rows.set(ref, status); },
  } });
  const result = await invoke(handler, call(input));
  assert.equal(result.result.isError, false);
  assert.equal(rows.get(result.result.structuredContent.request_ref), 'NO_SIGNAL');
  assert.equal(calls, 1);
});

test('journal failure or backend failure never becomes an eligible reply', async () => {
  const { makeRouterHandler } = await import('../router/handler.mjs');
  for (const fault of ['admit', 'backend', 'finish', 'admit-timeout']) {
    let calls = 0;
    const rows = new Map();
    const handler = makeRouterHandler({ catalog: [], authToken: 'test-router', shardAuthToken: 'test-shard', feedbackWriter: feedback,
      semanticJournalTimeoutMs: 20,
      semanticJournal: {
        admit: async ref => { if (fault === 'admit') throw Error('private'); if (fault === 'admit-timeout') return new Promise(() => {}); rows.set(ref, 'ADMITTED'); },
        finish: async (ref, status) => { if (fault === 'finish') throw Error('private'); rows.set(ref, status); },
      },
      semanticSearch: async (_, { requestRef }) => {
        calls += 1;
        if (fault === 'backend') throw Error('private');
        return { ...empty, request_ref: requestRef };
      },
    });
    const result = await (await handler.fetch(new Request('https://router.test/mcp', { method: 'POST', headers: { authorization: 'Bearer test-router' }, body: JSON.stringify(call(input)) }))).json();
    assert.equal(result.result.isError, true);
    assert.equal(calls, fault.startsWith('admit') ? 0 : 1);
    assert.deepEqual([...rows.values()], fault === 'backend' ? ['FAILED'] : fault === 'finish' ? ['ADMITTED'] : []);
    assert.equal(result.result.content[0].text, 'SEMANTIC_BACKEND_UNAVAILABLE');
  }
});
