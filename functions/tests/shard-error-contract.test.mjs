import test from 'node:test';
import assert from 'node:assert/strict';
import { makeShardHandler } from '../shard/handler.mjs';

const authToken = 'synthetic-fixture';
const generation = 'a'.repeat(64);

function request(path, body) {
  return new Request('https://fixture.invalid' + path, {
    method: 'POST',
    headers: { authorization: 'Bearer ' + authToken, 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
}

test('dependency failures retain the generic public response regardless of error classification', async (t) => {
  t.mock.method(console, 'error', () => {});
  for (const message of ['QUERY_OUT_OF_BOUNDS', 'TIME_BOUNDS_INVERTED', 'fixture dependency failure']) {
    const handler = makeShardHandler(async () => { throw new Error(message); }, { authToken });
    for (const [path, body] of [
      ['/search', { query: 'fixture' }],
      ['/session-read', { generation_id: generation, session_id: 'fixture' }],
    ]) {
      const result = await handler.fetch(request(path, body));
      assert.equal(result.status, 503);
      assert.deepEqual(await result.json(), { error: 'QUERY_FAILED' });
    }
  }
});

test('public validation codes are preserved for every supported input check', async () => {
  const cases = [
    ['/search', { query: 'fixture', generation_id: null }, 'GENERATION_OUT_OF_BOUNDS'],
    ['/search', { query: '' }, 'QUERY_OUT_OF_BOUNDS'],
    ['/search', { scopes: ['unknown'] }, 'SCOPES_OUT_OF_BOUNDS'],
    ['/search', { limit: 0 }, 'LIMIT_OUT_OF_BOUNDS'],
    ['/search', { search_mode: 'unknown' }, 'SEARCH_MODE_OUT_OF_BOUNDS'],
    ['/search', { session_id: '' }, 'SESSION_OUT_OF_BOUNDS'],
    ['/search', { from_time: 'unknown' }, 'TIME_OUT_OF_BOUNDS'],
    ['/search', { from_time: 2, to_time: 1 }, 'TIME_BOUNDS_INVERTED'],
    ['/search', { result_shape: 'grouped_v1', limit: 8, candidate_budget: 7 }, 'CANDIDATE_BUDGET_OUT_OF_BOUNDS'],
    ['/search', { result_shape: 'unknown' }, 'RESULT_SHAPE_OUT_OF_BOUNDS'],
    ['/search', { result_shape: 'grouped_v1', grouping: 'unknown' }, 'GROUPING_OUT_OF_BOUNDS'],
    ['/search', { candidate_budget: 8 }, 'CANDIDATE_BUDGET_REQUIRES_GROUPED_RESULT'],
    ['/search', { grouping: 'unknown' }, 'GROUPING_CONTROL_INVALID'],
    ['/session-read', { generation_id: generation, session_id: 'fixture', ordinal: -1 }, 'ORDINAL_OUT_OF_BOUNDS'],
    ['/session-read', { generation_id: generation, session_id: 'fixture', message_id: '' }, 'MESSAGE_OUT_OF_BOUNDS'],
    ['/session-read', { generation_id: generation, session_id: 'fixture', offset: -1 }, 'OFFSET_OUT_OF_BOUNDS'],
    ['/session-read', { generation_id: generation, session_id: 'fixture', max_chars: 0 }, 'CHAR_BUDGET_OUT_OF_BOUNDS'],
  ];
  let calls = 0;
  const handler = makeShardHandler(async () => { calls++; }, { authToken });
  for (const [path, fields, code] of cases) {
    const result = await handler.fetch(request(path, { query: 'fixture', ...fields }));
    assert.equal(result.status, 400, code);
    assert.deepEqual(await result.json(), { error: code });
  }
  assert.equal(calls, 0);
});
