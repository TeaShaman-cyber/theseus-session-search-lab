import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createTelemetryFromEnv } from '../telemetry.mjs';

test('OTLP environment headers are parsed and sent only to the configured local collector', async t => {
  const received = [];
  const server = createServer((req, res) => {
    received.push({ path: req.url, headers: req.headers });
    req.resume();
    req.on('end', () => {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end('{}');
    });
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => { server.closeAllConnections(); return new Promise(resolve => server.close(resolve)); });
  const keys = ['OTEL_EXPORTER_OTLP_ENDPOINT', 'OTEL_EXPORTER_OTLP_HEADERS', 'OTEL_EXPORTER_OTLP_TRACES_HEADERS', 'OTEL_EXPORTER_OTLP_METRICS_HEADERS'];
  const original = keys.map(key => process.env[key]);
  t.after(() => keys.forEach((key, index) => {
    if (original[index] === undefined) delete process.env[key]; else process.env[key] = original[index];
  }));
  for (const key of keys) delete process.env[key];
  const disabled = createTelemetryFromEnv({ serviceName: 'synthetic' });
  assert.equal(disabled.enabled, false);
  await disabled.shutdown();
  process.env.OTEL_EXPORTER_OTLP_ENDPOINT = 'http://127.0.0.1:' + server.address().port + '///';
  for (const [raw, expected] of [
    [undefined, {}],
    ['', {}],
    ['x-testZ,=skip,  =blank', {}],
    ['x-test=one,x-test=two,x-encoded=hello%20world%2Ctest%3D1,x-eq=a=b', { 'x-test': 'two', 'x-encoded': 'hello world,test=1', 'x-eq': 'a=b' }],
  ]) {
    if (raw === undefined) delete process.env.OTEL_EXPORTER_OTLP_HEADERS;
    else process.env.OTEL_EXPORTER_OTLP_HEADERS = raw;
    const runtime = createTelemetryFromEnv({ serviceName: 'synthetic', flushTimeoutMs: 1500 });
    const start = received.length;
    try {
      assert.equal(runtime.enabled, true);
      await runtime.withRequest(new Request('https://synthetic.invalid/health'), 'health', async () => new Response('ok'));
      await runtime.forceFlush();
      const sent = received.slice(start);
      assert.ok(sent.some(r => r.path === '/v1/traces'));
      assert.ok(sent.some(r => r.path === '/v1/metrics'));
      for (const req of sent) {
        for (const key of ['x-test', 'x-encoded', 'x-eq']) assert.equal(req.headers[key], expected[key]);
      }
    } finally { await runtime.shutdown(); }
  }
  process.env.OTEL_EXPORTER_OTLP_HEADERS = 'x-test=%ZZ';
  assert.throws(() => createTelemetryFromEnv({ serviceName: 'synthetic' }), URIError);
});
