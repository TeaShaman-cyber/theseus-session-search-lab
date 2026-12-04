// Fixed private semantic backend, configured only by the trusted runtime.
// The router owns the deadline; the caller's signal covers body consumption.
const MAX_RESPONSE_BYTES = 1048576 + 4096;
const REQUEST_REF = /^[0-9a-f]{32}$/;

async function boundedResponse(response, maxBytes) {
  if (!response.ok || !response.headers.get('content-type')?.toLowerCase().startsWith('application/json')) {
    if (response.body) await response.body.cancel();
    throw new Error('SEMANTIC_HTTP_FAILED');
  }
  const length = response.headers.get('content-length');
  if (length !== null && (!/^\d+$/.test(length) || Number(length) > maxBytes)) {
    if (response.body) await response.body.cancel();
    throw new Error('SEMANTIC_RESPONSE_LIMIT');
  }
  if (!response.body) throw new Error('SEMANTIC_HTTP_FAILED');
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let bytes = 0;
  let raw = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      bytes += value.byteLength;
      if (bytes > maxBytes) throw new Error('SEMANTIC_RESPONSE_LIMIT');
      raw += decoder.decode(value, { stream: true });
    }
    raw += decoder.decode();
    return JSON.parse(raw);
  } catch (error) {
    await reader.cancel().catch(() => {});
    if (error?.message === 'SEMANTIC_RESPONSE_LIMIT') throw error;
    throw new Error('SEMANTIC_HTTP_FAILED');
  } finally {
    reader.releaseLock();
  }
}

export function makeSemanticSearch({ endpoint, token, fetchImpl = fetch, maxResponseBytes = MAX_RESPONSE_BYTES }) {
  let url;
  try {
    url = new URL(endpoint);
  } catch {
    throw new Error('SEMANTIC_ENDPOINT_INVALID');
  }
  const loopback = url.hostname === '127.0.0.1' || url.hostname === '[::1]';
  if (!(url.protocol === 'https:' || (url.protocol === 'http:' && loopback))
      || url.username || url.password || url.search || url.hash
      || url.pathname !== '/v1/semantic-search') throw new Error('SEMANTIC_ENDPOINT_INVALID');
  if (typeof token !== 'string' || !/^[!-~]{32,256}$/.test(token)) throw new Error('SEMANTIC_CREDENTIAL_INVALID');
  if (!Number.isSafeInteger(maxResponseBytes) || maxResponseBytes < 2 || maxResponseBytes > MAX_RESPONSE_BYTES) {
    throw new Error('SEMANTIC_RESPONSE_BUDGET_INVALID');
  }
  return async ({ query, limit }, { requestRef, signal }) => {
    if (typeof requestRef !== 'string' || !REQUEST_REF.test(requestRef) || !signal) {
      throw new Error('SEMANTIC_REQUEST_INVALID');
    }
    let response;
    try {
      response = await fetchImpl(url, {
        method: 'POST', redirect: 'error', signal,
        headers: { authorization: 'Bearer ' + token, 'content-type': 'application/json' },
        body: JSON.stringify({ query, limit, request_ref: requestRef }),
      });
    } catch {
      throw new Error('SEMANTIC_HTTP_FAILED');
    }
    return boundedResponse(response, maxResponseBytes);
  };
}
