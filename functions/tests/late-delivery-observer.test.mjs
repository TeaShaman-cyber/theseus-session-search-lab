import test from 'node:test';
import assert from 'node:assert/strict';
import { observeCase } from '../experiments/late-delivery/observe-core.mjs';

const revision = 'a'.repeat(64);

function runCase(action) {
  let now = 0;
  let marker;
  const controller = new AbortController();
  const result = observeCase('late', 7.7, {
    revision,
    now: () => now,
    schedule: fn => { marker = fn; return 1; },
    cancel: () => {},
    makeSignal: () => controller.signal,
    request: async () => action({
      advance: ms => { now = ms; },
      fire: () => marker(),
      abort: () => { controller.abort(); throw controller.signal.reason; },
    }),
  });
  return result;
}
const valid = { revision, case: 'late', delaySeconds: 7.7, sqlClientMs: 7700,
  result: 'SYNTHETIC_COMPLETE' };

test('late body before delayed shadow callback is accepted by race, not strict clock', async () => {
  const x = await runCase(({ advance }) => { advance(8100); return valid; });
  assert.equal(x.shadow5s, 'COMPLETE');
  assert.equal(x.strict5s, 'TIMEOUT');
  assert.equal(x.deliveryMs, 8100);
});
test('shadow timeout preserves a later valid body', async () => {
  const x = await runCase(({ advance, fire }) => {
    advance(5001); fire(); advance(8100); return valid;
  });
  assert.equal(x.shadow5s, 'TIMEOUT');
  assert.equal(x.observation15s, 'COMPLETE');
  assert.equal(x.deliveryMs, 8100);
});
test('horizon abort records right-censoring instead of throwing', async () => {
  const x = await runCase(({ advance, fire, abort }) => {
    advance(5001); fire(); advance(15002); abort();
  });
  assert.equal(x.shadow5s, 'TIMEOUT');
  assert.equal(x.observation15s, 'CENSORED');
  assert.equal(x.deliveryMs, null);
  assert.equal(x.elapsedMs, 15002);
});
test('invalid or failed response is not a censored successful delivery', async () => {
  const invalid = await runCase(({ advance }) => { advance(100); return {}; });
  assert.equal(invalid.observation15s, 'INVALID_RESPONSE');
  assert.equal(invalid.deliveryMs, null);
  assert.equal(invalid.shadow5s, 'FAILED');
  const failed = await runCase(() => { throw Error('private data'); });
  assert.equal(failed.observation15s, 'FAILED');
  assert.equal(failed.deliveryMs, null);
  assert.ok(!JSON.stringify(failed).includes('private data'));
});
test('body observed after delayed horizon callback is recorded but outside strict horizon', async () => {
  const x = await runCase(({ advance }) => { advance(15100); return valid; });
  assert.equal(x.observation15s, 'OUTSIDE_HORIZON');
  assert.equal(x.deliveryMs, 15100);
});

test('stale deployment cannot be accepted', async () => {
  const x = await runCase(() => ({ ...valid, revision: 'b'.repeat(64) }));
  assert.equal(x.observation15s, 'INVALID_RESPONSE');
  assert.equal(x.deliveryMs, null);
});
