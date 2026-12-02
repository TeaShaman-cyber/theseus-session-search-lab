import test from 'node:test';
import assert from 'node:assert/strict';
import { makeRouterHandler } from '../router/handler.mjs';
import { mergeGroupedShardOutcomes } from '../router/core.mjs';
import { localOutcome, modelRequest, fixedDeadlineRange, pathSensitiveDeadlineRange, budgetedAuto } from './timed-router-model.mjs';

const DEADLINE = 10;
const terminalKinds = ['empty', 'hit', 'stale', 'error', 'timeout', 'not-ready'];
const catalogFor = (inputs) => inputs.map((input, i) => ({
  shard_id: 'synthetic-000' + (i + 1),
  provider: 'synthetic',
  generation_id: String(i + 1).repeat(64),
  state: input.kind === 'not-ready' ? 'BUILDING' : 'READY',
  url: 'https://synthetic-' + (i + 1) + '.test/search',
}));

function* vectors(alphabet, length) {
  if (length === 0) { yield []; return; }
  for (const first of alphabet) {
    for (const rest of vectors(alphabet, length - 1)) yield [first, ...rest];
  }
}

function payload(shard, kind) {
  const occurrence = { session_id: 's-' + shard.shard_id, message_id: 'm', ordinal: 1 };
  const groups = kind === 'hit' ? [{
    text: 'synthetic ' + shard.shard_id, representative: occurrence,
    occurrences: [occurrence], occurrence_count: 1,
  }] : [];
  return {
    status: groups.length ? 'FOUND' : 'NO_SIGNAL',
    generation_binding: 'router_pinned_v1',
    generation_id: kind === 'stale' ? '0'.repeat(64) : shard.generation_id,
    shard_id: shard.shard_id, provider: shard.provider,
    grouping: 'exact_text_v1', candidate_count: groups.length,
    returned_group_count: groups.length, groups,
  };
}

function assertWave(actual, expected, catalog) {
  assert.equal(actual.status, expected.status);
  assert.deepEqual(actual.queried_shards, expected.queried.map(i => catalog[i].shard_id));
  assert.deepEqual(actual.unavailable_shards, expected.unavailable.map(([i, reason]) => ({
    shard_id: catalog[i].shard_id, reason,
  })));
  assert.deepEqual(actual.groups.map(g => [
    g.representative.shard_id, g.representative.generation_id,
  ]), expected.hits.map(i => [catalog[i].shard_id, catalog[i].generation_id]));
}

test('abstract model distinguishes deadline tie orders and unready from timeout', () => {
  for (const kind of ['empty', 'hit', 'stale', 'error']) {
    assert.equal(localOutcome({ kind, at: 9 }, 10).terminal, kind);
    assert.equal(localOutcome({ kind, at: 10, replyFirst: true }, 10).terminal, kind);
    assert.equal(localOutcome({ kind, at: 10, replyFirst: false }, 10).terminal, 'timeout');
    assert.equal(localOutcome({ kind, at: 11 }, 10).terminal, 'timeout');
  }
  assert.deepEqual(localOutcome({ kind: 'not-ready' }, 10), { terminal: 'not-ready', elapsed: 0 });
  assert.deepEqual(localOutcome({ kind: 'timeout' }, 10), { terminal: 'timeout', elapsed: 10 });
});

test('exhaustive six-shard terminal quotient agrees with real merge and preserves provenance', () => {
  let checked = 0;
  for (const kinds of vectors(terminalKinds, 6)) {
    const inputs = kinds.map(kind => ({ kind, at: 1 }));
    const catalog = catalogFor(inputs);
    const outcomes = catalog.flatMap((shard, i) => {
      const kind = kinds[i];
      if (kind === 'not-ready') return [];
      if (kind === 'timeout' || kind === 'error') {
        return [{ shard, ok: false, reason: kind === 'timeout' ? 'TIMEOUT' : 'QUERY_FAILED' }];
      }
      return [{ shard, ok: true, body: payload(shard, kind) }];
    });
    const expected = modelRequest({ mode: 'strict', strict: inputs, deadline: DEADLINE });
    assertWave(mergeGroupedShardOutcomes(catalog, outcomes, 8), expected, catalog);
    checked++;
  }
  assert.equal(checked, 46656);
});

// A finite event scheduler. Each event is atomic and promise jobs are drained
// before the next event, including when both events have the same timestamp.
function virtualClock(t, timerSlip = 0) {
  let now = 0;
  let serial = 0;
  const events = new Map();
  function schedule(delay, order, fn) {
    const id = ++serial;
    events.set(id, { at: now + delay, order, fn, id });
    return id;
  }
  t.mock.method(globalThis, 'setTimeout', (fn, delay, ...args) =>
    schedule(delay + timerSlip, 1, () => fn(...args)));
  t.mock.method(globalThis, 'clearTimeout', id => events.delete(id));
  const drain = () => new Promise(resolve => setImmediate(resolve));
  return {
    get now() { return now; },
    schedule,
    async run(pending) {
      let completed = false;
      let result;
      let finishedAt;
      let error;
      pending.then(value => {
        completed = true;
        result = value;
        finishedAt = now;
      }, reason => { completed = true; error = reason; });
      await drain();
      let steps = 0;
      while (events.size) {
        assert.ok(++steps <= 100, 'bounded scheduler');
        const event = [...events.values()].sort((a, b) =>
          a.at - b.at || a.order - b.order || a.id - b.id)[0];
        events.delete(event.id);
        now = event.at;
        event.fn();
        await drain();
      }
      if (error) throw error;
      assert.ok(completed, 'model run deadlocked');
      now = 0;
      return { result, finishedAt };
    },
  };
}

const alphabet = [
  ...['empty', 'hit', 'stale', 'error'].flatMap(kind => [
    { kind, at: 9 },
    { kind, at: 10, replyFirst: true },
    { kind, at: 10, replyFirst: false },
    { kind, at: 11 },
  ]),
  { kind: 'timeout' }, { kind: 'not-ready' },
];

async function compareHandler(clock, mode, first, recall) {
  const catalog = catalogFor(first);
  const calls = [];
  const signals = [];
  const handler = makeRouterHandler({
    catalog, authToken: 'synthetic-router', shardAuthToken: 'synthetic-shard',
    shardTimeoutMs: DEADLINE,
    fetchImpl: async (url, init) => {
      const i = catalog.findIndex(s => s.url === url);
      const input = JSON.parse(init.body);
      const initial = mode === 'auto' && input.search_mode === 'recall' ? recall[i] : first[i];
      const previous = calls.find(c => c.i === i && c.mode === input.search_mode);
      const planned = previous ? (initial.retry ?? initial) : initial;
      calls.push({ i, mode: input.search_mode, generation: input.generation_id });
      signals.push({ signal: init.signal, planned, body: init.body, initiallyAborted: init.signal.aborted });
      // Headers arrive immediately; deadline still covers body parsing.
      // Ignore abort intentionally: a late body must not change the result.
      return {
        ok: true,
        json: () => new Promise((resolve, reject) => {
          if (planned.kind === 'timeout') return;
          clock.schedule(planned.at, planned.replyFirst ? 0 : 2, () => {
            if (planned.kind === 'error') reject(new Error('synthetic'));
            else resolve(payload(catalog[i], planned.kind));
          });
        }),
      };
    },
  });
  const resultPromise = handler.fetch(new Request('https://router.test/search', {
    method: 'POST',
    headers: { authorization: 'Bearer synthetic-router', 'content-type': 'application/json' },
    body: JSON.stringify({ query: 'synthetic', search_mode: mode, limit: 8 }),
  })).then(response => response.json());
  const { result, finishedAt } = await clock.run(resultPromise);
  const expected = modelRequest({ mode, strict: first, recall, deadline: DEADLINE, retryOnTimeout: true });
  assertWave(result, expected, catalog);
  assert.equal(result.retrieval.effective_mode, expected.effectiveMode);
  assert.equal(finishedAt, expected.elapsed);
  const expectedCalls = expected.dispatches.map(([i, phase]) => ({
    i, mode: phase, generation: catalog[i].generation_id,
  }));
  assert.deepEqual(calls, expectedCalls);
  for (const [index, { signal, planned, body, initiallyAborted }] of signals.entries()) {
    assert.equal(initiallyAborted, false);
    assert.equal(signal.aborted, localOutcome(planned, DEADLINE).terminal === 'timeout');
    const original = calls.findIndex(c => c.i === calls[index].i && c.mode === calls[index].mode);
    if (original !== index) {
      assert.equal(signals[original].signal.aborted, true);
      assert.notEqual(signal, signals[original].signal);
      assert.equal(body, signals[original].body);
    }
  }
}

test('two-shard timed transition model agrees with actual handler for every class and wave', async t => {
  const clock = virtualClock(t);
  const empty = [{ kind: 'empty', at: 9 }, { kind: 'empty', at: 9 }];
  let checked = 0;
  for (const first of vectors(alphabet, 2)) {
    for (const mode of ['strict', 'recall', 'auto']) {
      await compareHandler(clock, mode, first, empty);
      checked++;
    }
  }
  // The second wave is reachable only after a complete strict miss.
  // Readiness is catalog-static, so not-ready is unreachable in wave two.
  for (const recall of vectors(alphabet.filter(x => x.kind !== 'not-ready'), 2)) {
    await compareHandler(clock, 'auto', empty, recall);
    checked++;
  }
  assert.equal(checked, 1261);
});

test('fixed-deadline symbolic interval equals brute-force integer feasibility', () => {
  for (let budget = 1; budget <= 20; budget++) {
    for (let overhead = 0; overhead <= budget; overhead++) {
      for (let upper = 0; upper <= budget; upper++) {
        const accepted = [];
        for (let deadline = 1; deadline <= budget; deadline++) {
          if (deadline > upper && 2 * deadline + overhead < budget) accepted.push(deadline);
        }
        const range = fixedDeadlineRange(budget, overhead, upper);
        assert.deepEqual(range, accepted.length ? [accepted[0], accepted.at(-1)] : null);
      }
    }
  }
  assert.deepEqual(fixedDeadlineRange(30000, 3000, 10000), [10001, 13499]);
  assert.equal(fixedDeadlineRange(30000, 10000, 10000), null);
});

test('browse uses the same deadline classes and does not advance on failure', async t => {
  const clock = virtualClock(t);
  for (const planned of alphabet) {
    const [shard] = catalogFor([planned]);
    const identity = { session_id: 'synthetic', shard_id: shard.shard_id, generation_id: shard.generation_id };
    const page = {
      ...identity, provider: shard.provider, generation_binding: 'router_pinned_v1',
      status: 'OK', session_coverage: 'PARTIAL_SESSION_SLICE', has_more: true,
      messages: [{ ordinal: 1, message_id: 'm', text: 'a', text_offset: 0,
        text_total_chars: 2, complete_message: false }],
      next_position: { ordinal: 1, message_id: 'm', offset: 1 },
    };
    let calls = 0;
    const router = makeRouterHandler({
      catalog: [shard], authToken: 'synthetic-router', shardAuthToken: 'synthetic-shard',
      shardTimeoutMs: DEADLINE,
      fetchImpl: async () => {
        calls++;
        return { ok: true, json: () => new Promise((resolve, reject) => {
          if (planned.kind === 'timeout') return;
          clock.schedule(planned.at, planned.replyFirst ? 0 : 2, () => {
            if (planned.kind === 'error') reject(new Error('synthetic'));
            else resolve(planned.kind === 'stale' ? { ...page, generation_id: '0'.repeat(64) } : page);
          });
        }) };
      },
    });
    const pending = router.fetch(new Request('https://router.test/mcp', {
      method: 'POST',
      headers: { authorization: 'Bearer synthetic-router', 'content-type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call',
        params: { name: 'session_browse', arguments: identity } }),
    })).then(response => response.json());
    const { result, finishedAt } = await clock.run(pending);
    const actual = result.result.structuredContent;
    const expected = localOutcome(planned, DEADLINE);
    const successful = ['hit', 'empty'].includes(expected.terminal);
    assert.equal(actual.status, successful ? 'OK' : 'BLOCKED');
    assert.equal(finishedAt, expected.elapsed);
    assert.equal(calls, expected.terminal === 'not-ready' ? 0 : 1);
    if (successful) {
      assert.equal(actual.messages.length, 1);
      assert.equal(typeof actual.next_cursor, 'string');
    } else {
      assert.deepEqual(actual.messages, []);
      assert.equal(actual.next_cursor, null);
      const reasons = { 'not-ready': 'NOT_READY', timeout: 'TIMEOUT', stale: 'STALE_GENERATION', error: 'QUERY_FAILED' };
      assert.equal(actual.unavailable_shards[0].reason, reasons[expected.terminal]);
    }
  }
});

test('delayed timer callback disproves a hard wall-clock guarantee', async t => {
  const clock = virtualClock(t, 2);
  const [shard] = catalogFor([{ kind: 'empty' }]);
  const router = makeRouterHandler({
    catalog: [shard], authToken: 'synthetic-router', shardAuthToken: 'synthetic-shard',
    shardTimeoutMs: 10,
    fetchImpl: async () => ({ ok: true, json: () => new Promise(resolve =>
      clock.schedule(11, 0, () => resolve(payload(shard, 'empty')))) }),
  });
  const pending = router.fetch(new Request('https://router.test/search', {
    method: 'POST',
    headers: { authorization: 'Bearer synthetic-router', 'content-type': 'application/json' },
    body: JSON.stringify({ query: 'synthetic', search_mode: 'strict' }),
  })).then(response => response.json());
  const { result, finishedAt } = await clock.run(pending);
  assert.equal(result.status, 'NO_SIGNAL');
  assert.equal(finishedAt, 11);
  // A nominal deadline is not a hard elapsed-time ceiling if timer delivery slips.
  assert.ok(finishedAt > 10);
});

test('shared horizon bounds all reachable two-wave states without false complete miss', () => {
  let checked = 0;
  // Catalog readiness does not change between waves.
  const secondAlphabet = alphabet.filter(x => x.kind !== 'not-ready');
  for (const strict of vectors(alphabet, 2)) {
    const first = modelRequest({ mode: 'strict', strict, deadline: 10 });
    const recalls = first.status === 'NO_SIGNAL' ? vectors(secondAlphabet, 2) : [[]];
    for (const recall of recalls) {
      for (const horizon of [10, 15, 20]) {
        const result = budgetedAuto({ strict, recall, cap: 10, horizon });
        assert.ok(result.elapsed <= horizon);
        if (result.status === 'NO_SIGNAL') {
          assert.equal(result.completedRecall, true);
          assert.deepEqual(result.unavailable, []);
        }
        if (first.status !== 'NO_SIGNAL') assert.equal(result.completedRecall, false);
        checked++;
      }
    }
  }
  assert.equal(checked, 4428);
  const fast = budgetedAuto({
    strict: [{ kind: 'empty', at: 500 }],
    recall: [{ kind: 'hit', at: 14500 }], cap: 15000, horizon: 26999,
  });
  assert.equal(fast.status, 'FOUND');
  assert.equal(fast.elapsed, 15000);
  const fixedFast = modelRequest({
    mode: 'auto', strict: [{ kind: 'empty', at: 500 }],
    recall: [{ kind: 'hit', at: 14500 }], deadline: 12000,
  });
  assert.equal(fixedFast.status, 'PARTIAL');
  const slow = budgetedAuto({
    strict: [{ kind: 'empty', at: 14000 }],
    recall: [{ kind: 'hit', at: 14000 }], cap: 15000, horizon: 26999,
  });
  assert.equal(slow.status, 'PARTIAL');
  assert.equal(slow.elapsed, 26999);
  const fixedSlow = modelRequest({
    mode: 'auto', strict: [{ kind: 'empty', at: 14000 }],
    recall: [{ kind: 'hit', at: 14000 }], deadline: 15000,
  });
  assert.equal(fixedSlow.status, 'FOUND');
  assert.ok(fixedSlow.elapsed + 3000 > 30000);
  const exhausted = budgetedAuto({
    strict: [{ kind: 'empty', at: 10, replyFirst: true }],
    recall: [{ kind: 'hit', at: 1 }], cap: 10, horizon: 10,
  });
  assert.equal(exhausted.status, 'PARTIAL');
  assert.equal(exhausted.completedRecall, false);
});

test('path-sensitive fixed deadline uses complete strict miss time, not two full waits', () => {
  // Independent reachable trace enumeration. Finite successful strict misses
  // have time <= strictUpper; a hang ends the strict wave at deadline.
  // Recall is reachable only from strict empty; successful recall can have
  // time <= recallUpper, or it can hang. Tie is not a guaranteed success.
  for (let budget = 1; budget <= 12; budget++) {
    for (let overhead = 0; overhead <= budget; overhead++) {
      for (let strictUpper = 0; strictUpper <= budget; strictUpper++) {
        for (let recallUpper = 0; recallUpper <= budget; recallUpper++) {
          const feasible = [];
          for (let deadline = 1; deadline <= budget; deadline++) {
            if (deadline <= strictUpper || deadline <= recallUpper) continue;
            const elapsed = [deadline]; // first-wave hang
            for (let first = 0; first <= strictUpper; first++) {
              elapsed.push(first + deadline); // second-wave hang
              for (let second = 0; second <= recallUpper; second++) {
                elapsed.push(first + second);
              }
            }
            if (Math.max(...elapsed) + overhead < budget) feasible.push(deadline);
          }
          assert.deepEqual(pathSensitiveDeadlineRange(budget, overhead, strictUpper, recallUpper),
            feasible.length ? [feasible[0], feasible.at(-1)] : null);
        }
      }
    }
  }
  assert.deepEqual(pathSensitiveDeadlineRange(30000, 3000, 10000, 10000), [10001, 16999]);
  assert.deepEqual(pathSensitiveDeadlineRange(30000, 3000, 1000, 14000), [14001, 25999]);
  assert.equal(pathSensitiveDeadlineRange(30000, 3000, 15000, 14000), null);
});

test('retry recovers only timed-out shards, keeps the pin, and discards late first responses', async t => {
  const clock = virtualClock(t);
  const empty = { kind: 'empty', at: 2 };
  const hit = { kind: 'hit', at: 2 };
  // First body arrives after timeout, after the second response has already won.
  const lateHit = { kind: 'hit', at: 18, retry: empty };
  const lateEmpty = { kind: 'empty', at: 18, retry: hit };
  for (const mode of ['strict', 'recall', 'auto']) {
    await compareHandler(clock, mode, [hit, lateEmpty], [empty, empty]);
    await compareHandler(clock, mode, [empty, lateHit], [empty, hit]);
    for (const kind of ['timeout', 'error', 'stale']) {
      await compareHandler(clock, mode,
        [hit, { kind: 'timeout', retry: { kind, at: 2 } }], [empty, empty]);
    }
  }
  await compareHandler(clock, 'auto',
    [{ kind: 'timeout', retry: empty }, empty],
    [hit, { kind: 'timeout', retry: hit }]);
});
