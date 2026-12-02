import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { waveBounds, replayWave } from './critical-path-model.mjs';

const intervals = [[0, 0], [0, 1], [0, 2], [1, 1], [1, 2], [2, 2]];
function* tuples(alphabet, n) {
  if (n === 0) { yield []; return; }
  for (const x of alphabet) {
    for (const rest of tuples(alphabet, n - 1)) yield [x, ...rest];
  }
}
function* integerPoints(bounds, i = 0, prefix = []) {
  if (i === bounds.length) { yield prefix; return; }
  for (let x = bounds[i][0]; x <= bounds[i][1]; x++) {
    yield* integerPoints(bounds, i + 1, [...prefix, x]);
  }
}

test('max-plus rectangular interval envelope equals exhaustive integer traces', () => {
  let boxes = 0;
  let points = 0;
  for (const box of tuples(intervals, 6)) {
    let lo = Infinity;
    let hi = -Infinity;
    for (const p of integerPoints(box)) {
      const t = Math.max(p[0] + p[1] + p[2], p[3] + p[4] + p[5]);
      lo = Math.min(lo, t);
      hi = Math.max(hi, t);
      points++;
    }
    assert.deepEqual(waveBounds([box.slice(0, 3), box.slice(3)]), [lo, hi]);
    boxes++;
  }
  assert.equal(boxes, 46656);
  assert.equal(points, 1000000);
});

test('censored components preserve unbounded upper limit', () => {
  assert.deepEqual(waveBounds([[[0, 0], [20, 20], [10, 10]],
    [[2, 2], [40, Infinity], [5, 5]]]), [47, Infinity]);
  for (const bad of [[], [[[1, 0], [0, 0], [0, 0]]], [[[-1, 1], [0, 0], [0, 0]]], [[[0, 0], [0, NaN], [0, 0]]],
    [[[0, 0], [0, "2"], [0, 0]]],
    [[[Infinity, Infinity], [0, 0], [0, 0]]], [[[0, 1], [0, 1]]]]) {
    assert.throws(() => waveBounds(bad));
  }
});

test('critical path can switch when the database or residual is improved', () => {
  const rows = [
    { shard: 'a', offsetMs: 0, dispatchMs: 100, dbMs: 90 },
    { shard: 'b', offsetMs: 0, dispatchMs: 99, dbMs: 1 },
  ];
  assert.deepEqual(replayWave(rows), {
    elapsed: 100, withoutDb: 98, withoutResidual: 90,
    critical: ['a'], criticalWithoutDb: ['b'], criticalWithoutResidual: ['a'],
  });
  assert.throws(() => replayWave([{ ...rows[0], dbMs: 101 }]));
  assert.throws(() => replayWave([rows[0], rows[0]]));
  assert.throws(() => replayWave(rows.map(r => ({ ...r, offsetMs: r.offsetMs + 5 }))));
});

test('seven frozen observed waves preserve max-plus and nonnegative handler residual', () => {
  const fixture = JSON.parse(readFileSync(new URL(
    '../../experiments/020-router-deadline-model/critical-path-observed.json', import.meta.url), 'utf8'));
  const requests = fixture.requests;
  assert.equal(requests.length, 6);
  assert.equal(requests.reduce((sum, r) => sum + r.waves.length, 0), 7);
  const critical = [];
  for (const r of requests) {
    let elapsed = 0;
    for (const w of r.waves) {
      assert.equal(w.length, 6);
      const result = replayWave(w);
      elapsed += result.elapsed;
      critical.push(result.critical[0]);
      assert.ok(result.withoutDb <= result.elapsed);
      assert.ok(result.withoutResidual <= result.elapsed);
    }
    // Router start timestamps are rounded to integer milliseconds.
    assert.ok(r.handlerMs - elapsed >= -2);
    assert.ok(r.handlerMs - elapsed < 20);
    if (r.wallMs !== null) assert.ok(r.wallMs > r.handlerMs);
  }
  assert.deepEqual(critical, [
    'gemini-0001', 'xai-0001', 'chatgpt-0002', 'xai-0001',
    'chatgpt-0003', 'deepseek-0001', 'chatgpt-0001',
  ]);
});
