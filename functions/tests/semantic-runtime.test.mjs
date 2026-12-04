import test from 'node:test';
import assert from 'node:assert/strict';
import { semanticRuntimeFromEnv } from '../router/semantic-runtime.mjs';

const env = {
  SESSION_SEARCH_SEMANTIC_ENABLED: 'true',
  SESSION_SEARCH_SEMANTIC_ENDPOINT: 'https://private.example.invalid/v1/semantic-search',
  SESSION_SEARCH_SEMANTIC_TOKEN: 'synthetic-test-token-not-for-production',
  SESSION_SEARCH_SEMANTIC_MAX_RESULTS: '40',
  SESSION_SEARCH_SEMANTIC_MAX_QUERY_CHARS: '1024',
};
test('semantic runtime stays disabled unless explicitly enabled', () => {
  assert.deepEqual(semanticRuntimeFromEnv({}, null), {});
  assert.deepEqual(semanticRuntimeFromEnv({...env, SESSION_SEARCH_SEMANTIC_ENABLED:'false'}, null), {});
});
test('enabled runtime binds existing journal and fixed transport, retains configurable budgets', () => {
  const result = semanticRuntimeFromEnv(env, async () => []);
  assert.equal(typeof result.semanticSearch, 'function');
  assert.equal(typeof result.semanticJournal.admit, 'function');
  assert.deepEqual(result.semanticLimits, {maxResults:40,maxQueryChars:1024});
  assert.equal(result.semanticTimeoutMs,30000);
});
test('enabled runtime refuses incomplete or invalid config before serving', () => {
  assert.throws(() => semanticRuntimeFromEnv(env, null), /SEMANTIC_FEEDBACK_REQUIRED/);
  for (const change of [{SESSION_SEARCH_SEMANTIC_ENDPOINT:''}, {SESSION_SEARCH_SEMANTIC_TOKEN:''},
    {SESSION_SEARCH_SEMANTIC_MAX_RESULTS:'51'}, {SESSION_SEARCH_SEMANTIC_TIMEOUT_MS:'NaN'}]) {
    assert.throws(() => semanticRuntimeFromEnv({...env,...change}, async () => []));
  }
});
