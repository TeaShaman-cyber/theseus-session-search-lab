import { createHash, timingSafeEqual } from 'node:crypto';

const cases = new Map([['/fast', 0.1], ['/late', 7.7], ['/tail', 8.9]]);

export function makeProbe({ digest, sleep }) {
  if (typeof digest !== 'string' || !/^[a-f0-9]{64}$/.test(digest)) {
    throw Error('PROBE_AUTH_NOT_CONFIGURED');
  }
  const expected = Buffer.from(digest, 'hex');
  return async request => {
    const token = request.headers.get('authorization') ?? '';
    const actual = createHash('sha256').update(token.slice(7)).digest();
    if (!token.startsWith('Bearer ') || !timingSafeEqual(expected, actual)) {
      return new Response(null, { status: 401 });
    }
    if (request.method !== 'POST') return new Response(null, { status: 405 });
    const path = new URL(request.url).pathname;
    const delaySeconds = cases.get(path);
    if (delaySeconds === undefined) return new Response(null, { status: 404 });
    const start = performance.now();
    try {
      await sleep(delaySeconds);
      return Response.json({
        case: path.slice(1), delaySeconds,
        sqlClientMs: performance.now() - start, result: 'SYNTHETIC_COMPLETE',
      });
    } catch {
      return Response.json({ result: 'SYNTHETIC_ERROR' }, { status: 502 });
    }
  };
}
