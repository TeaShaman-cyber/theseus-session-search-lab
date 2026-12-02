// Operator-only: URL and independent lab token supplied via the environment.
// No arbitrary local file reads, redirects or retries.
import { observeCase, parseLabUrl, checkUnauthenticated } from './observe-core.mjs';

const base = parseLabUrl(process.env.SS386_LAB_URL ?? '');
const token = process.env.SS386_LAB_TOKEN ?? '';
if (!/^[a-f0-9]{64}$/.test(token)) throw Error('INVALID_LAB_TOKEN');
const revision = process.env.SS386_LAB_REVISION ?? '';
if (!/^[a-f0-9]{64}$/.test(revision)) throw Error('INVALID_REVISION');
const endpoint = name => new URL(base.pathname.replace(/\/$/, '') + '/' + name, base.origin);
await checkUnauthenticated(() => fetch(endpoint('fast'), {
  method: 'POST', redirect: 'error', signal: AbortSignal.timeout(15000),
}));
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
