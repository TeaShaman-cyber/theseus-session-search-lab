// The shadow timer models callback ordering, not a hard wall-clock cutoff.
export async function observeCase(name, delay, {
  revision, request, now = () => performance.now(), schedule = setTimeout,
  cancel = clearTimeout, makeSignal = () => AbortSignal.timeout(15000),
}) {
  if (typeof revision !== 'string' || !/^[a-f0-9]{64}$/.test(revision)) throw Error('INVALID_REVISION');
  const start = now();
  let shadow = null;
  let body = null;
  let outcome = 'FAILED';
  const signal = makeSignal();
  const marker = schedule(() => { shadow = now() - start; }, 5000);
  try {
    const value = await request(signal);
    if (value?.result === 'SYNTHETIC_COMPLETE' && value.case === name
        && value.revision === revision && value.delaySeconds === delay && Number.isFinite(value.sqlClientMs)
        && value.sqlClientMs >= 0) {
      body = value;
      outcome = 'COMPLETE';
    } else {
      outcome = 'INVALID_RESPONSE';
    }
  } catch (error) {
    // An unrelated transport/validation failure is not a horizon observation.
    if (signal.aborted && error === signal.reason) outcome = 'CENSORED';
  } finally {
    cancel(marker);
  }
  const elapsed = now() - start;
  const round = value => Math.round(value * 1000) / 1000;
  return {
    case: name, configuredSqlDelaySeconds: delay,
    sqlClientMs: body ? round(body.sqlClientMs) : null,
    deliveryMs: body ? round(elapsed) : null, elapsedMs: round(elapsed),
    shadowTimerMs: shadow === null ? null : round(shadow),
    shadow5s: shadow !== null ? 'TIMEOUT' : body ? 'COMPLETE' : 'FAILED',
    strict5s: body ? (elapsed < 5000 ? 'COMPLETE' : 'TIMEOUT') : 'UNKNOWN',
    observation15s: body && elapsed >= 15000 ? 'OUTSIDE_HORIZON' : outcome,
  };
}
