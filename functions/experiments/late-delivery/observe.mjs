// Operator-only: URL and independent lab token supplied via the environment.
// No arbitrary local file reads, redirects or retries.
import { observeCase } from './observe-core.mjs';

const base = new URL(process.env.SS386_LAB_URL ?? '');
if (base.protocol !== 'https:' || base.username || base.password
    || base.search || base.hash || base.port) {
  throw Error('INVALID_LAB_URL');
}
const token = process.env.SS386_LAB_TOKEN ?? '';
if (!/^[a-f0-9]{64}$/.test(token)) throw Error('INVALID_LAB_TOKEN');
const revision = process.env.SS386_LAB_REVISION ?? '';
if (!/^[a-f0-9]{64}$/.test(revision)) throw Error('INVALID_REVISION');
const endpoint = name => new URL(base.pathname.replace(/\/$/, '') + '/' + name, base.origin);
const denied = await fetch(endpoint('fast'), {
  method: 'POST', redirect: 'error', signal: AbortSignal.timeout(15000),
});
if (denied.status !== 401) throw Error('AUTH_GUARD_FAILED');
const results = [];
for (const [name, delay] of [['fast', 0.1], ['late', 7.7], ['tail', 8.9]]) {
  results.push(await observeCase(name, delay, {
    revision,
    request: async signal => {
      const res = await fetch(endpoint(name), {
        method: 'POST', redirect: 'error', headers: { authorization: 'Bearer ' + token },
        signal,
      });
      if (!res.ok) throw Error('HTTP_NOT_SUCCESS');
      return res.json();
    },
  }));
}
console.log(JSON.stringify(results, null, 2));
