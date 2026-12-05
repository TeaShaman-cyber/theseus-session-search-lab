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

test('bound runtime rejects missing catalog and invalid roster pin', () => {
  const sha = 'a'.repeat(64);
  const bound = { ...env, SESSION_SEARCH_SEMANTIC_ROSTER_SHA256: sha };
  assert.throws(() => semanticRuntimeFromEnv(bound, async () => []), /SEMANTIC_CANDIDATE_CONFIG/);
  const catalog = [{ shard_id: 's', state: 'READY', generation_id: sha, provider: 'chatgpt' }];
  assert.throws(() => semanticRuntimeFromEnv({ ...bound, SESSION_SEARCH_SEMANTIC_ROSTER_SHA256: '' },
    async () => [], catalog), /SEMANTIC_CANDIDATE_CONFIG/);
  assert.equal(typeof semanticRuntimeFromEnv(bound, async () => [], catalog).semanticSearch, 'function');
});

test('direct runtime needs both independently scoped services and pins, no legacy endpoint', () => {
  const sha='a'.repeat(64);
  const direct={
    SESSION_SEARCH_SEMANTIC_ENABLED:'true', SESSION_SEARCH_SEMANTIC_BACKEND:'direct',
    SESSION_SEARCH_SEMANTIC_EMBEDDING_ENDPOINT:'https://embed.test/v1/embeddings',
    SESSION_SEARCH_SEMANTIC_EMBEDDING_TOKEN:'t'.repeat(32),
    SESSION_SEARCH_SEMANTIC_QDRANT_COLLECTION_URL:'https://qdrant.test/collections/demo',
    SESSION_SEARCH_SEMANTIC_QDRANT_READ_KEY:'synthetic-reader',
    SESSION_SEARCH_SHARD_AUTH_TOKEN:'synthetic-shard-token',
    SESSION_SEARCH_SEMANTIC_READY:JSON.stringify({status:'READY',generation:sha,distinct:1,coverage:'PARTIAL_PROJECTION',shards:[{shard_id:'s',generation_id:sha}]}),
  };
  const catalog=[{shard_id:'s',state:'READY',generation_id:sha,provider:'chatgpt',url:'https://shard.test/search'}];
  const result=semanticRuntimeFromEnv(direct,async()=>[],catalog);
  assert.equal(typeof result.semanticSearch,'function');
  assert.equal(typeof result.semanticJournal.admit,'function');
  for(const name of Object.keys(direct).filter(k=>k!=='SESSION_SEARCH_SEMANTIC_ENABLED'&&k!=='SESSION_SEARCH_SEMANTIC_BACKEND')){
    const incomplete={...direct};
    delete incomplete[name];
    assert.throws(()=>semanticRuntimeFromEnv(incomplete,async()=>[],catalog));
  }
  assert.throws(()=>semanticRuntimeFromEnv({...direct,SESSION_SEARCH_SEMANTIC_ENDPOINT:env.SESSION_SEARCH_SEMANTIC_ENDPOINT},async()=>[],catalog),/SEMANTIC_RUNTIME_CONFIG/);
});
