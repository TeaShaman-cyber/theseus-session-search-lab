import test from 'node:test';
import assert from 'node:assert/strict';
import { SpanStatusCode } from '@opentelemetry/api';
import { InMemoryMetricExporter, AggregationTemporality } from '@opentelemetry/sdk-metrics';
import { InMemorySpanExporter } from '@opentelemetry/sdk-trace';
import { createTelemetryRuntime } from '../telemetry.mjs';
import { makeShardHandler } from '../shard/handler.mjs';

const traceId = '1'.repeat(32);
const dispatchId = '2'.repeat(16);
const token = 'PRIVATE_AUTH_SENTINEL';
const generation = 'a'.repeat(64);

function request(path = '/search', traceparent = `00-${traceId}-${dispatchId}-01`) {
  const body = path === '/search'
    ? { query: 'PRIVATE_QUERY_SENTINEL', generation_id: generation }
    : { session_id: 'PRIVATE_SESSION_SENTINEL', generation_id: generation };
  return new Request('https://private-host.invalid' + path, {
    method: 'POST',
    headers: {
      authorization: 'Bearer ' + token, traceparent,
      tracestate: 'client=PRIVATE_STATE_SENTINEL',
      'content-type': 'application/json',
    },
    body: JSON.stringify(body),
  });
}

function collectLogs(t) {
  const records = [];
  t.mock.method(console, 'info', value => records.push(JSON.parse(value)));
  return records;
}

test('native phase log precedes a pending DB call even with OTLP disabled', async t => {
  const logs = collectLogs(t);
  let entered;
  const started = new Promise(resolve => { entered = resolve; });
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  const handler = makeShardHandler(async () => {
    entered();
    return pending;
  }, { authToken: token });
  const responsePromise = handler.fetch(request());
  await started;
  assert.equal(logs.length, 1);
  assert.equal(logs[0].event, 'session_search_db_client_start');
  assert.equal(logs[0].trace_id, traceId);
  assert.equal(logs[0].dispatch_span_id, dispatchId);
  assert.match(logs[0].request_ref, /^[0-9a-f]{32}$/);
  release({ status: 'NO_SIGNAL', generation_id: generation, hits: [] });
  assert.equal((await responsePromise).status, 200);
  assert.equal(logs.length, 2);
  assert.equal(logs[1].event, 'session_search_db_client_end');
  assert.equal(logs[1].request_ref, logs[0].request_ref);
  assert.equal(logs[1].trace_id, traceId);
  assert.ok(Number.isFinite(logs[1].elapsed_ms) && logs[1].elapsed_ms >= 0);
  assert.equal(JSON.stringify(logs).includes('PRIVATE_'), false);
});

test('native phase logs report DB failure without raw error or malformed traceparent', async t => {
  const logs = collectLogs(t);
  const handler = makeShardHandler(async () => {
    throw new Error('PRIVATE_DB_SENTINEL');
  }, { authToken: token });
  const response = await handler.fetch(request('/search', 'PRIVATE_MALFORMED_SENTINEL'));
  assert.equal(response.status, 503);
  assert.equal((await response.json()).error, 'QUERY_FAILED');
  assert.deepEqual(logs.map(record => record.event), ['session_search_db_client_start', 'session_search_db_client_error']);
  assert.equal(logs[1].request_ref, logs[0].request_ref);
  assert.equal(logs[0].trace_id, undefined);
  assert.equal(logs[0].dispatch_span_id, undefined);
  assert.equal(JSON.stringify(logs).includes('PRIVATE_'), false);
});

for (const failing of [false, true]) {
  test('SQL client span is a child of shard server span: ' + (failing ? 'failure' : 'success'), async t => {
    const logs = collectLogs(t);
    const spanExporter = new InMemorySpanExporter();
    const telemetry = createTelemetryRuntime({
      serviceName: 'session-search-shard',
      traceExporter: spanExporter,
      metricExporter: new InMemoryMetricExporter(AggregationTemporality.CUMULATIVE),
    });
    t.after(() => telemetry.shutdown());
    const handler = makeShardHandler(async () => {
      if (failing) throw new Error('PRIVATE_DB_SENTINEL');
      return { status: 'OK', generation_id: generation, session_id: 'PRIVATE_SESSION_SENTINEL' };
    }, { authToken: token, telemetry });
    const response = await handler.fetch(request('/session-read'));
    assert.equal(response.status, failing ? 503 : 200);
    const spans = spanExporter.getFinishedSpans();
    const parent = spans.find(span => span.name === 'session_search.browse');
    const child = spans.find(span => span.name === 'session_search.db_client');
    assert.ok(parent);
    assert.ok(child);
    assert.equal(parent.parentSpanContext.spanId, dispatchId);
    assert.equal(child.parentSpanContext.spanId, parent.spanContext().spanId);
    assert.equal(child.spanContext().traceId, traceId);
    assert.equal(child.attributes['db.system.name'], 'postgresql');
    assert.equal(child.attributes['db.operation.name'], 'SELECT');
    assert.equal(child.status.code, failing ? SpanStatusCode.ERROR : SpanStatusCode.OK);
    assert.equal(logs[0].trace_id, traceId);
    assert.equal(logs[0].dispatch_span_id, dispatchId);
    assert.equal(logs[0].request_ref, parent.attributes['session_search.request_ref']);
    assert.equal(logs[0].route, 'browse');
    assert.equal(logs[1].event, failing ? 'session_search_db_client_error' : 'session_search_db_client_end');
    assert.equal(JSON.stringify({ logs, attrs: spans.map(span => span.attributes), events: child.events }).includes('PRIVATE_'), false);
  });
}

test('diagnostic logging failure does not alter successful DB execution', async t => {
  t.mock.method(console, 'info', () => { throw new Error('LOG_SINK_FAILED'); });
  let calls = 0;
  const handler = makeShardHandler(async () => {
    calls += 1;
    return { status: 'NO_SIGNAL', generation_id: generation, hits: [] };
  }, { authToken: token });
  assert.equal((await handler.fetch(request())).status, 200);
  assert.equal(calls, 1);
});

test('unauthorized or invalid requests do not emit database phases', async t => {
  const logs = collectLogs(t);
  const handler = makeShardHandler(async () => assert.fail('must not execute'), { authToken: token });
  const denied = new Request(request(), { headers: { authorization: 'Bearer invalid' } });
  assert.equal((await handler.fetch(denied)).status, 401);
  const invalid = new Request('https://shard.invalid/search', {
    method: 'POST', headers: { authorization: 'Bearer ' + token, 'content-type': 'application/json' },
    body: JSON.stringify({ query: '' }),
  });
  assert.equal((await handler.fetch(invalid)).status, 400);
  assert.deepEqual(logs, []);
});
