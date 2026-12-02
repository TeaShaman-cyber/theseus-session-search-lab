import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { makeProbe } from '../experiments/late-delivery/probe.mjs';

const revision = 'a'.repeat(64);
const token = 'synthetic-test-only';
const digest = createHash('sha256').update(token).digest('hex');
const request = (path, bearer = token, method = 'POST') =>
  new Request('https://example.invalid' + path, {
    method, headers: { authorization: 'Bearer ' + bearer },
  });

test('probe rejects unauthenticated and unsupported requests before SQL', async () => {
  let calls = 0;
  const handler = makeProbe({ revision, digest, sleep: async () => { calls++; } });
  assert.equal((await handler(request('/late', 'wrong'))).status, 401);
  assert.equal((await handler(request('/late', token, 'GET'))).status, 405);
  assert.equal((await handler(request('/arbitrary'))).status, 404);
  assert.equal(calls, 0);
  assert.throws(() => makeProbe({ revision, digest: '', sleep: async () => {} }));
  assert.throws(() => makeProbe({ revision: '', digest, sleep: async () => {} }));
});

test('one bounded synthetic SQL delay per authorized fixed case', async () => {
  const calls = [];
  const handler = makeProbe({ revision, digest, sleep: async seconds => { calls.push(seconds); } });
  for (const [name, seconds] of [['fast', 0.1], ['late', 7.7], ['tail', 8.9]]) {
    const response = await handler(request('/' + name));
    assert.equal(response.status, 200);
    const value = await response.json();
    assert.equal(value.revision, revision);
    assert.equal(value.case, name);
    assert.equal(value.delaySeconds, seconds);
    assert.equal(value.result, 'SYNTHETIC_COMPLETE');
    assert.ok(Number.isFinite(value.sqlClientMs) && value.sqlClientMs >= 0);
  }
  assert.deepEqual(calls, [0.1, 7.7, 8.9]);
});

test('SQL failure returns a bounded error without leaking raw details', async () => {
  const handler = makeProbe({ revision, digest, sleep: async () => { throw Error('private-detail'); } });
  const response = await handler(request('/late'));
  assert.equal(response.status, 502);
  assert.deepEqual(await response.json(), { result: 'SYNTHETIC_ERROR' });
});
