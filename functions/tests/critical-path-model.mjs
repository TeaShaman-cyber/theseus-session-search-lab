// Research-only max-plus model. Each shard has offset, DB-client and residual
// component intervals, in milliseconds. Infinity means unknown upper bound.
export function waveBounds(paths) {
  if (!Array.isArray(paths) || paths.length === 0) throw new Error('EMPTY_WAVE');
  const sums = paths.map(path => {
    if (!Array.isArray(path) || path.length !== 3) throw new Error('INVALID_PATH');
    for (const interval of path) {
      if (!Array.isArray(interval) || interval.length !== 2
          || !Number.isFinite(interval[0]) || interval[0] < 0
          || typeof interval[1] !== 'number' || !(interval[1] >= interval[0])) throw new Error('INVALID_INTERVAL');
    }
    return [path.reduce((sum, x) => sum + x[0], 0),
      path.reduce((sum, x) => sum + x[1], 0)];
  });
  return [Math.max(...sums.map(x => x[0])), Math.max(...sums.map(x => x[1]))];
}

export function replayWave(rows) {
  if (!Array.isArray(rows) || rows.length === 0
      || new Set(rows.map(r => r.shard)).size !== rows.length) throw new Error('INVALID_WAVE');
  for (const r of rows) {
    if (![r.offsetMs, r.dispatchMs, r.dbMs].every(x => Number.isFinite(x) && x >= 0)
        || r.dbMs > r.dispatchMs) throw new Error('INVALID_OBSERVATION');
  }
  if (!rows.some(r => r.offsetMs === 0)) throw new Error('INVALID_WAVE_ORIGIN');
  function evaluate(cost) {
    const totals = rows.map(r => r.offsetMs + cost(r));
    const elapsed = Math.max(...totals);
    return { elapsed, critical: rows.filter((_, i) => totals[i] === elapsed).map(r => r.shard) };
  }
  const original = evaluate(r => r.dispatchMs);
  const noDb = evaluate(r => r.dispatchMs - r.dbMs);
  const noResidual = evaluate(r => r.dbMs);
  return {
    elapsed: original.elapsed, withoutDb: noDb.elapsed, withoutResidual: noResidual.elapsed,
    critical: original.critical, criticalWithoutDb: noDb.critical,
    criticalWithoutResidual: noResidual.critical,
  };
}

// Bounds for the count of valid deliveries strictly before a finite horizon.
// Infinity is allowed only as the upper endpoint (unknown or no completion).
// Sharp on a rectangular set; correlations may narrow, not widen, the bounds.
export function strictDeliveryCountBounds(intervals, deadline) {
  if (!Array.isArray(intervals) || !Number.isFinite(deadline) || deadline < 0) {
    throw new Error('INVALID_HORIZON');
  }
  let guaranteed = 0;
  let possible = 0;
  for (const interval of intervals) {
    if (!Array.isArray(interval) || interval.length !== 2
        || !Number.isFinite(interval[0]) || interval[0] < 0
        || typeof interval[1] !== 'number' || !(interval[1] >= interval[0])) {
      throw new Error('INVALID_INTERVAL');
    }
    if (interval[1] < deadline) guaranteed++;
    if (interval[0] < deadline) possible++;
  }
  return [guaranteed, possible];
}
