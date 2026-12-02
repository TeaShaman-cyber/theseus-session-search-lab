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
  let marker;
  try {
    const pending = request(signal);
    marker = schedule(() => { shadow = now() - start; }, 5000);
    const value = await pending;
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
    if (marker !== undefined) cancel(marker);
  }
  const elapsed = now() - start;
  const round = value => Math.round(value * 1000) / 1000;
  return {
    case: name, configuredSqlDelaySeconds: delay,
    sqlClientMs: body ? round(body.sqlClientMs) : null,
    deliveryMs: body ? round(elapsed) : null, elapsedMs: round(elapsed),
    shadowTimerMs: shadow === null ? null : round(shadow),
    shadow5s: shadow !== null ? 'TIMEOUT' : body ? 'COMPLETE' : 'FAILED',
    strict5s: body ? (elapsed < 5000 ? 'COMPLETE' : 'TIMEOUT')
      : outcome === 'CENSORED' && elapsed >= 5000 ? 'TIMEOUT' : 'UNKNOWN',
    observation15s: body && elapsed >= 15000 ? 'OUTSIDE_HORIZON' : outcome,
  };
}


export function parseLabUrl(value) {
  let base;
  try {
    base = new URL(value);
  } catch {
    throw Error('INVALID_LAB_URL');
  }
  if (base.protocol !== 'https:' || base.username || base.password
      || base.search || base.hash || base.port) {
    throw Error('INVALID_LAB_URL');
  }
  return base;
}

export async function checkUnauthenticated(request) {
  let response;
  try {
    response = await request();
  } catch {
    throw Error('AUTH_CONTROL_FAILED');
  }
  if (response.status !== 401) throw Error('AUTH_GUARD_FAILED');
}
