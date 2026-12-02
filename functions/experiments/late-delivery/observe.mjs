// Operator-only observer: config and token remain in a private local directory.
// No retries or alternate targets; the endpoint is the isolated lab function.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const directory = process.argv[2];
if (!directory) throw Error('PRIVATE_DIRECTORY_REQUIRED');
const config = JSON.parse(readFileSync(join(directory, 'function.json'), 'utf8'));
const base = new URL(config.invocation_url);
if (base.protocol !== 'https:' || base.username || base.password) {
  throw Error('INVALID_LAB_URL');
}
const token = readFileSync(join(directory, 'probe.token'), 'utf8').trim();
const endpoint = name => base.href.replace(/\/$/, '') + '/' + name;
const denied = await fetch(endpoint('fast'), {
  method: 'POST', redirect: 'error', signal: AbortSignal.timeout(15000),
});
if (denied.status !== 401) throw Error('AUTH_GUARD_FAILED');
const results = [];
for (const [name, delay] of [['fast', 0.1], ['late', 7.7], ['tail', 8.9]]) {
  const start = performance.now();
  let shadow = null;
  const marker = setTimeout(() => { shadow = performance.now() - start; }, 5000);
  try {
    const res = await fetch(endpoint(name), {
      method: 'POST', redirect: 'error', headers: { authorization: 'Bearer ' + token },
      signal: AbortSignal.timeout(15000),
    });
    if (!res.ok) throw Error('HTTP_NOT_SUCCESS');
    const x = await res.json();
    if (x.result !== 'SYNTHETIC_COMPLETE' || x.case !== name
        || x.delaySeconds !== delay || !Number.isFinite(x.sqlClientMs) || x.sqlClientMs < 0) {
      throw Error('INVALID_BODY');
    }
    const elapsed = performance.now() - start;
    const round = value => Math.round(value * 1000) / 1000;
    results.push({
      case: name, configuredSqlDelaySeconds: delay, sqlClientMs: round(x.sqlClientMs),
      deliveryMs: round(elapsed), shadowTimerMs: shadow === null ? null : round(shadow),
      strict5s: elapsed < 5000 ? 'COMPLETE' : 'TIMEOUT',
      observation15s: elapsed < 15000 ? 'COMPLETE' : 'OUTSIDE_HORIZON',
    });
  } catch {
    // Do not export transport exceptions, URLs or response text.
    throw Error('OBSERVATION_NOT_VERIFIED');
  } finally {
    clearTimeout(marker);
  }
}
console.log(JSON.stringify(results, null, 2));
