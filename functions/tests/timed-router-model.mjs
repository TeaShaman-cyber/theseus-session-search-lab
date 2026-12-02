// Abstract timed transition system; no imports from the implementation.
// Time is logical integer time, not measured wall-clock latency.
export function localOutcome(input, deadline) {
  if (input.kind === 'not-ready') return { terminal: 'not-ready', elapsed: 0 };
  if (input.kind === 'timeout') return { terminal: 'timeout', elapsed: deadline };
  const arrives = input.at < deadline || (input.at === deadline && input.replyFirst);
  return arrives
    ? { terminal: input.kind, elapsed: input.at }
    : { terminal: 'timeout', elapsed: deadline };
}

const reasons = {
  'not-ready': 'NOT_READY', timeout: 'TIMEOUT', stale: 'STALE_GENERATION', error: 'QUERY_FAILED',
};

function wave(inputs, deadline, mode, retryOnTimeout = false) {
  const first = inputs.map(input => localOutcome(input, deadline));
  const retries = retryOnTimeout
    ? first.flatMap((state, i) => state.terminal === 'timeout' ? [i] : [])
    : [];
  const states = first.map((state, i) => {
    if (!retries.includes(i)) return state;
    const second = localOutcome(inputs[i].retry ?? inputs[i], deadline);
    return { terminal: second.terminal, elapsed: state.elapsed + second.elapsed };
  });
  const queried = [];
  const unavailable = [];
  const hits = [];
  for (const [i, state] of states.entries()) {
    if (state.terminal !== 'not-ready') queried.push(i);
    if (state.terminal === 'hit') hits.push(i);
    if (Object.hasOwn(reasons, state.terminal)) unavailable.push([i, reasons[state.terminal]]);
  }
  return {
    status: unavailable.length ? 'PARTIAL' : hits.length ? 'FOUND' : 'NO_SIGNAL',
    queried, unavailable, hits, elapsed: Math.max(0, ...states.map(s => s.elapsed)),
    effectiveMode: mode, dispatches: [...queried, ...retries].map(i => [i, mode]),
  };
}

export function modelRequest({ mode, strict, recall, deadline, retryOnTimeout = false }) {
  const first = wave(strict, deadline, mode === 'auto' ? 'strict' : mode, retryOnTimeout);
  if (mode !== 'auto' || first.status !== 'NO_SIGNAL') return first;
  const second = wave(recall, deadline, 'recall', retryOnTimeout);
  return {
    ...second, elapsed: first.elapsed + second.elapsed,
    dispatches: [...first.dispatches, ...second.dispatches],
  };
}

// A strict response-before-timeout and two-wave outer-budget guarantee,
// CONDITIONAL on a proven complete-delivery upper bound and overhead bound.
// U < D, 2D + H < B. Integer milliseconds; equality is intentionally unsafe.
export function fixedDeadlineRange(budget, overhead, upper) {
  const lo = Math.max(1, upper + 1);
  const hi = Math.floor((budget - overhead - 1) / 2);
  return lo <= hi ? [lo, hi] : null;
}

// Candidate policy only, not deployed: horizon already reserves all overhead
// and one unit before the outer deadline. No automatic retry of PARTIAL.
export function budgetedAuto({ strict, recall, cap, horizon }) {
  const first = wave(strict, Math.min(cap, horizon), 'strict');
  if (first.status !== 'NO_SIGNAL') return { ...first, completedRecall: false };
  const remaining = horizon - first.elapsed;
  if (remaining <= 0) {
    // Abstract reason, not a new public API error code.
    return { ...first, status: 'PARTIAL', completedRecall: false,
      unavailable: strict.map((_, i) => [i, 'RECALL_BUDGET_EXHAUSTED']) };
  }
  const second = wave(recall, Math.min(cap, remaining), 'recall');
  return {
    ...second, elapsed: first.elapsed + second.elapsed,
    dispatches: [...first.dispatches, ...second.dispatches],
    completedRecall: second.status !== 'PARTIAL',
  };
}

// Stronger path-sensitive result: the second wave is reachable only after
// a valid complete strict miss, bounded by strictUpper rather than D.
// Accept all bounded valid replies, also terminate hung requests inside B.
export function pathSensitiveDeadlineRange(budget, overhead, strictUpper, recallUpper) {
  const lo = Math.max(1, strictUpper + 1, recallUpper + 1);
  const hi = budget - overhead - strictUpper - 1;
  return lo <= hi ? [lo, hi] : null;
}
