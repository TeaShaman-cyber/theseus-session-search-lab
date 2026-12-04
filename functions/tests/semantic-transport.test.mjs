import test from 'node:test';
import assert from 'node:assert/strict';
import { makeSemanticSearch } from '../router/semantic-transport.mjs';

const endpoint = 'https://private.example.invalid/v1/semantic-search';
const token = 'synthetic-test-token-not-for-production';
const ref = 'a'.repeat(32);
const args = { query: 'example', limit: 3 };
const signal = new AbortController().signal;
const value = { request_ref: ref, status: 'NO_SIGNAL' };

test('fixed backend request carries router identity and cancellation signal', async () => {
  const search = makeSemanticSearch({ endpoint, token, fetchImpl: async (url, init) => {
    assert.equal(String(url), endpoint);
    assert.equal(init.redirect, 'error');
    assert.equal(init.signal, signal);
    assert.equal(new Headers(init.headers).get('authorization'), 'Bearer ' + token);
    assert.deepEqual(JSON.parse(init.body), { ...args, request_ref: ref });
    return Response.json(value);
  }});
  assert.deepEqual(await search(args, { requestRef: ref, signal }), value);
});

test('reject unexpected endpoint configuration and bound response body', async () => {
  for (const url of ['http://example.invalid/v1/semantic-search', endpoint+'?x=1', endpoint+'/other', 'https://user:pass@example.invalid/v1/semantic-search']) {
    assert.throws(() => makeSemanticSearch({ endpoint: url, token }), /SEMANTIC_ENDPOINT_INVALID/);
  }
  const search = makeSemanticSearch({ endpoint, token, maxResponseBytes: 32, fetchImpl: async () => new Response('x'.repeat(33), { headers: { 'content-type': 'application/json' } }) });
  await assert.rejects(search(args, { requestRef: ref, signal }), /SEMANTIC_RESPONSE_LIMIT/);
});

test('errors do not expose upstream diagnostics or retry', async () => {
  let calls = 0;
  const search = makeSemanticSearch({ endpoint, token, fetchImpl: async () => { calls += 1; return Response.json({ error: 'private detail' }, { status: 500 }); } });
  await assert.rejects(search(args, { requestRef: ref, signal }), /SEMANTIC_HTTP_FAILED/);
  assert.equal(calls, 1);
});
