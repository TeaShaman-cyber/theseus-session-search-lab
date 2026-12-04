// Local synthetic integration: actual router + HTTP transport + feedback writer.
import assert from 'node:assert/strict';
import { makeRouterHandler } from '../../functions/router/handler.mjs';
import { semanticRuntimeFromEnv } from '../../functions/router/semantic-runtime.mjs';
import { makeFeedbackWriter, makeFeedbackReader } from '../../functions/router/feedback.mjs';

const rows = new Map();
const requests = new Map();
async function sql(statement, values) {
  if (statement.startsWith('INSERT INTO session_feedback.semantic_requests_v1')) {
    if (requests.has(values[0])) return [];
    requests.set(values[0], 'ADMITTED');
    return [{ request_ref: values[0] }];
  }
  if (statement.startsWith('UPDATE session_feedback.semantic_requests_v1')) {
    if (requests.get(values[0]) === 'ADMITTED') requests.set(values[0], values[1]);
    return [];
  }
  if (statement.startsWith('SELECT status FROM session_feedback.semantic_requests_v1')) {
    return requests.has(values[0]) ? [{status: requests.get(values[0])}] : [];
  }
  if (statement.startsWith('INSERT INTO session_feedback.records_v0')) {
    if (rows.has(values[0])) return [];
    rows.set(values[0], JSON.parse(values[1]));
    return [{ feedback_ref: values[0] }];
  }
  if (statement.startsWith('SELECT record FROM session_feedback.records_v0')) {
    return rows.has(values[0]) ? [{ record: rows.get(values[0]) }] : [];
  }
  throw new Error('UNEXPECTED_TEST_SQL');
}

const handler = makeRouterHandler({
  catalog: [], authToken: 'synthetic-router', shardAuthToken: 'synthetic-shard',
  ...semanticRuntimeFromEnv({
    SESSION_SEARCH_SEMANTIC_ENABLED: 'true',
    SESSION_SEARCH_SEMANTIC_ENDPOINT: 'http://127.0.0.1:' + process.argv[2] + '/v1/semantic-search',
    SESSION_SEARCH_SEMANTIC_TOKEN: 'synthetic-test-token-not-for-production',
    SESSION_SEARCH_SEMANTIC_MAX_QUERY_CHARS: '1024',
    SESSION_SEARCH_SEMANTIC_MAX_RESULTS: '40',
  }, sql),
  feedbackWriter: makeFeedbackWriter(sql), feedbackReader: makeFeedbackReader(sql),
});
async function invoke(name, args) {
  const request = new Request('https://router.invalid/mcp', {
    method: 'POST', headers: { authorization: 'Bearer synthetic-router' },
    body: JSON.stringify({ id: 1, method: 'tools/call', params: { name, arguments: args } }),
  });
  const result = await (await handler.fetch(request)).json();
  assert.equal(result.result.isError, false);
  return result.result.structuredContent;
}
const search = await invoke('session_search', {
  query: 'Which instruction says to preserve the archive?', search_mode: 'semantic', limit: 35,
});
assert.equal(search.status, 'FOUND');
assert.equal(search.groups.length, 3);
assert.equal(search.feedback_required, true);
assert.deepEqual([...requests.entries()], [[search.request_ref, 'FOUND']]);
const args = {
  baseline_request_ref: search.request_ref, failure_class: 'unknown',
  operator: { name: 'semantic_pilot_assessment', version: 'v1' },
  outcome: 'unknown', notes: 'usefulness: unknown',
};
const ack = await invoke('session_feedback', args);
assert.equal(ack.status, 'RECORDED');
const replay = await invoke('session_feedback', args);
assert.equal(replay.status, 'UNCHANGED');
const read = await invoke('session_feedback_get', { feedback_ref: ack.feedback_ref });
assert.equal(read.status, 'FOUND');
assert.equal(read.feedback.baseline_request_ref, search.request_ref);
assert.equal(rows.size, 1);
console.log(JSON.stringify({ search, feedback_readback: true, exact_replay: true }));
