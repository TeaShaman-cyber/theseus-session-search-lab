import test from 'node:test';
import assert from 'node:assert/strict';
import { handleMcpRequest } from '../router/core.mjs';

const search = 'session_search';
const feedback = 'session_feedback';
const browse = 'session_browse';
const read = 'session_feedback_get';
const coverage = 'session_coverage';
const names = [search, feedback, browse, read, coverage];
const args = {
  [search]: { query: ' synthetic ' },
  [feedback]: { baseline_request_ref: 'a'.repeat(32), failure_class: 'test', operator: { name: 'test', version: 'v1' }, outcome: 'unknown' },
  [browse]: { session_id: 's', shard_id: 'chatgpt-0001', generation_id: 'b'.repeat(64) },
  [read]: { feedback_ref: 'c'.repeat(32) },
  [coverage]: { provider: 'chatgpt', from_time: 0 },
};
const expected = {
  [search]: { query: 'synthetic', scopes: ['dialogue', 'evidence'], limit: 8, search_mode: 'strict', session_id: null, from_time: null, to_time: null },
  [feedback]: { ...args[feedback], result_request_ref: null, notes: null },
  [browse]: args[browse],
  [read]: args[read],
  [coverage]: { provider: 'chatgpt', session_id: null, from_time: 0, to_time: null },
};
const request = (name, input, id = 0) => ({
  jsonrpc: '2.0', id, method: 'tools/call', params: { name, arguments: input },
});
const unknown = { jsonrpc: '2.0', id: 0, error: { code: -32602, message: 'unknown tool' } };
const errorResult = (text) => ({
  jsonrpc: '2.0', id: 0, result: { content: [{ type: 'text', text }], isError: true },
});
const successResult = (value) => ({
  jsonrpc: '2.0', id: 0,
  result: { content: [{ type: 'text', text: JSON.stringify(value) }], structuredContent: value, isError: false },
});

test('MCP discovery and invocation agree for all optional handler combinations', async () => {
  for (let mask = 0; mask < 16; mask += 1) {
    const enabled = names.filter((_, index) => index === 0 || (mask & (1 << (index - 1))));
    const calls = [];
    const callbacks = names.map(name => enabled.includes(name) ? async (input) => {
      calls.push([name, input]);
      return { status: 'SYNTHETIC', name };
    } : null);
    const listed = await handleMcpRequest({ id: 0, method: 'tools/list' }, ...callbacks);
    assert.deepEqual(listed.result.tools.map(tool => tool.name), [search, coverage, browse, feedback, read].filter(name => enabled.includes(name)));
    assert.deepEqual(calls, []);
    for (const name of names) {
      const prior = calls.length;
      const result = await handleMcpRequest(request(name, args[name]), ...callbacks);
      if (enabled.includes(name)) {
        assert.deepEqual(result, successResult({ status: 'SYNTHETIC', name }));
        assert.equal(calls.length, prior + 1);
        assert.deepEqual(calls.at(-1), [name, expected[name]]);
      } else {
        assert.deepEqual(result, unknown);
        assert.equal(calls.length, prior);
      }
    }
  }
});

test('MCP failures use the same tool-error envelope for every handler', async () => {
  for (const [index, name] of names.entries()) {
    for (const failure of [new Error('SYNTHETIC_FAILURE'), 'SYNTHETIC_FAILURE']) {
      for (const asynchronous of [false, true]) {
        let calls = 0;
        const fail = () => { calls += 1; throw failure; };
        const callbacks = names.map((_, i) => i === index
          ? (asynchronous ? async () => fail() : fail)
          : () => assert.fail('wrong handler'));
        assert.deepEqual(await handleMcpRequest(request(name, args[name]), ...callbacks), errorResult('SYNTHETIC_FAILURE'));
        assert.equal(calls, 1);
      }
    }
  }
});

test('MCP validation fails before dispatch and preserves error identity', async () => {
  const callbacks = names.map(() => () => assert.fail('validation must precede dispatch'));
  const cases = [
    [search, {}, 'QUERY_OUT_OF_BOUNDS'],
    [search, { query: 'x'.repeat(513) }, 'QUERY_OUT_OF_BOUNDS'],
    [search, { query: 'x', scopes: ['hidden'] }, 'SCOPES_OUT_OF_BOUNDS'],
    [search, { query: 'x', limit: 0 }, 'LIMIT_OUT_OF_BOUNDS'],
    [search, { query: 'x', limit: 101 }, 'LIMIT_OUT_OF_BOUNDS'],
    [search, { query: 'x', limit: 1.5 }, 'LIMIT_OUT_OF_BOUNDS'],
    [search, { query: 'x', session_id: '' }, 'SESSION_OUT_OF_BOUNDS'],
    [search, { query: 'x', session_id: 'x'.repeat(513) }, 'SESSION_OUT_OF_BOUNDS'],
    [search, { query: 'x', search_mode: 1 }, 'SEARCH_MODE_OUT_OF_BOUNDS'],
    [coverage, {}, 'COVERAGE_TIME_REQUIRED'],
    [coverage, { from_time: 1, provider: '' }, 'COVERAGE_PROVIDER_INVALID'],
    [coverage, { from_time: 1, provider: 'x'.repeat(65) }, 'COVERAGE_PROVIDER_INVALID'],
    [coverage, { from_time: 1, session_id: '' }, 'COVERAGE_SESSION_INVALID'],
    [coverage, { from_time: 1, session_id: 'x'.repeat(513) }, 'COVERAGE_SESSION_INVALID'],
    [coverage, { from_time: '1' }, 'COVERAGE_TIME_INVALID'],
    [coverage, { from_time: 2, to_time: 1 }, 'COVERAGE_TIME_INVERTED'],
    [feedback, { ...args[feedback], outcome: 'invalid' }, 'FEEDBACK_OUTCOME_INVALID'],
    [read, { feedback_ref: 'invalid' }, 'FEEDBACK_REF_INVALID'],
  ];
  for (const [name, input, code] of cases) {
    assert.deepEqual(await handleMcpRequest(request(name, input), ...callbacks), errorResult(code));
  }
});

test('MCP method envelopes preserve id, notification and unknown-method behavior', async () => {
  const fail = () => assert.fail('must not dispatch');
  const init = await handleMcpRequest({ id: 'init', method: 'initialize' }, fail);
  assert.equal(init.id, 'init');
  assert.equal(init.result.protocolVersion, '2025-06-18');
  assert.deepEqual(await handleMcpRequest({ id: 0, method: 'ping' }, fail), { jsonrpc: '2.0', id: 0, result: {} });
  assert.equal(await handleMcpRequest({ method: 'notifications/initialized' }, fail), null);
  assert.deepEqual(await handleMcpRequest({ method: 'other' }, fail), { jsonrpc: '2.0', id: null, error: { code: -32601, message: 'method not found' } });
  assert.deepEqual(await handleMcpRequest(request('unknown', {}), fail), unknown);
});
