import test from 'node:test';
import assert from 'node:assert/strict';
import { SpanStatusCode } from '@opentelemetry/api';
import { InMemoryMetricExporter, AggregationTemporality } from '@opentelemetry/sdk-metrics';
import { InMemorySpanExporter } from '@opentelemetry/sdk-trace';
import { createTelemetryRuntime } from '../telemetry.mjs';

function setup(t, options = {}) {
  const spanExporter = new InMemorySpanExporter();
  const metricExporter = new InMemoryMetricExporter(AggregationTemporality.CUMULATIVE);
  const telemetry = createTelemetryRuntime({
    serviceName: 'synthetic', traceExporter: spanExporter, metricExporter,
    ...options,
  });
  t.after(() => telemetry.shutdown());
  return { telemetry, spanExporter, metricExporter };
}

const request = () => new Request('https://test.invalid/search?query=PRIVATE_SENTINEL');
const shard = { provider: 'chatgpt', shard_id: 'chatgpt-0001', generation_id: 'a'.repeat(64) };

function points(exporter, name) {
  return exporter.getMetrics().at(-1).scopeMetrics.flatMap(scope => scope.metrics)
    .find(metric => metric.descriptor.name === name).dataPoints;
}

test('runtime rejects incomplete configuration and invalid flush budgets', () => {
  const config = { serviceName: 'test', traceExporter: new InMemorySpanExporter(),
    metricExporter: new InMemoryMetricExporter(AggregationTemporality.CUMULATIVE) };
  for (const field of Object.keys(config)) {
    assert.throws(() => createTelemetryRuntime({ ...config, [field]: undefined }),
      { message: 'TELEMETRY_RUNTIME_CONFIG_INVALID' });
  }
  for (const flushTimeoutMs of [0, -1, NaN, Infinity, '10']) {
    assert.throws(() => createTelemetryRuntime({ ...config, flushTimeoutMs }),
      { message: 'TELEMETRY_FLUSH_TIMEOUT_INVALID' });
  }
});

test('request lifecycle records a returned 503 and an exception exactly once each', async t => {
  const { telemetry, spanExporter, metricExporter } = setup(t);
  const response = new Response('unavailable', { status: 503 });
  assert.equal(await telemetry.withRequest(request(), 'search', async scope => {
    scope.setErrorClass('timeout');
    return response;
  }), response);
  const error = new Error('PRIVATE_SENTINEL');
  await assert.rejects(telemetry.withRequest(request(), 'search', async () => { throw error; }),
    actual => actual === error);
  const spans = spanExporter.getFinishedSpans();
  assert.equal(spans.length, 2);
  assert.deepEqual(spans.map(span => span.status.code), [SpanStatusCode.ERROR, SpanStatusCode.ERROR]);
  assert.deepEqual(spans.map(span => span.attributes['session_search.error_class']), ['timeout', 'internal']);
  assert.ok(spans.every(span => span.attributes['session_search.status_class'] === '5xx'));
  const counts = points(metricExporter, 'session_search_requests');
  assert.equal(counts.reduce((total, point) => total + point.value, 0), 2);
  assert.equal(JSON.stringify(spans.map(span => span.attributes)).includes('PRIVATE_SENTINEL'), false);
});

test('dispatch lifecycle preserves success, timeout, readiness, upstream and thrown outcomes', async t => {
  const { telemetry, spanExporter, metricExporter } = setup(t);
  const outcomes = [
    { ok: true, body: { status: 'FOUND' } },
    { ok: false, reason: 'TIMEOUT' },
    { ok: false, reason: 'NOT_READY' },
    { ok: false, reason: 'OTHER' },
    undefined,
  ];
  for (const outcome of outcomes) {
    assert.equal(await telemetry.withDispatch(undefined, shard, {}, async headers => {
      assert.match(headers.get('traceparent'), /^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/);
      return outcome;
    }), outcome);
  }
  const failure = new Error('PRIVATE_SENTINEL');
  await assert.rejects(telemetry.withDispatch(undefined, shard, {}, async () => { throw failure; }),
    actual => actual === failure);
  await telemetry.forceFlush();
  const spans = spanExporter.getFinishedSpans();
  assert.equal(spans.length, 6);
  assert.deepEqual(spans.map(span => span.attributes['session_search.error_class']),
    ['none', 'timeout', 'not_ready', 'upstream', 'upstream', 'upstream']);
  assert.deepEqual(spans.map(span => span.attributes['session_search.status_class']),
    ['2xx', '5xx', '5xx', '5xx', '5xx', '5xx']);
  assert.deepEqual(spans.map(span => span.status.code),
    [SpanStatusCode.OK, ...Array(5).fill(SpanStatusCode.ERROR)]);
  const counts = points(metricExporter, 'session_search_shard_dispatches');
  assert.equal(counts.reduce((total, point) => total + point.value, 0), 6);
  assert.equal(JSON.stringify(metricExporter.getMetrics()).includes(shard.generation_id), false);
  assert.equal(JSON.stringify(spans.map(span => span.attributes)).includes('PRIVATE_SENTINEL'), false);
});

test('enabled runtime tolerates semantic failures and logs only bounded event names', async t => {
  const log = t.mock.method(console, 'error', () => {});
  const { telemetry, spanExporter } = setup(t, {
    semanticEvents: {
      capture() { throw new Error('PRIVATE_SENTINEL'); },
      async flush() { throw new Error('PRIVATE_SENTINEL'); },
      async shutdown() { throw new Error('PRIVATE_SENTINEL'); },
    },
  });
  const response = new Response('ok');
  assert.equal(await telemetry.withRequest(request(), 'unknown-route', async scope => {
    scope.emitSemantic('test', {});
    scope.setErrorClass('PRIVATE_SENTINEL');
    scope.setFeedbackCorrelation({ feedbackRef: 'PRIVATE_SENTINEL' });
    scope.setResult({ resultStatus: 'PRIVATE_SENTINEL', provider: 'PRIVATE_SENTINEL' });
    return response;
  }), response);
  const [span] = spanExporter.getFinishedSpans();
  assert.equal(span.attributes['session_search.route'], 'not_found');
  assert.equal(span.attributes['session_search.error_class'], 'internal');
  assert.equal(span.attributes['session_search.result_status'], 'UNKNOWN');
  assert.equal(span.attributes['session_search.feedback_ref'], undefined);
  assert.equal(span.attributes['session_search.provider'], undefined);
  assert.deepEqual(log.mock.calls.map(call => JSON.parse(call.arguments[0]).event),
    ['session_search_semantic_events_capture_failed', 'session_search_semantic_events_flush_failed']);
});

test('rejected exporter flush cannot replace request response or log private error text', async t => {
  const log = t.mock.method(console, 'error', () => {});
  const exporter = new InMemorySpanExporter();
  exporter.forceFlush = async () => { throw new Error('PRIVATE_SENTINEL'); };
  const { telemetry } = setup(t, { traceExporter: exporter });
  const response = new Response('ok');
  assert.equal(await telemetry.withRequest(request(), 'search', async () => response), response);
  assert.ok(log.mock.calls.some(call => JSON.parse(call.arguments[0]).event === 'session_search_telemetry_flush_failed'));
  assert.equal(JSON.stringify(log.mock.calls.map(call => call.arguments)).includes('PRIVATE_SENTINEL'), false);
});

test('semantic phase errors preserve original error and close the span without private data', async t => {
  const { telemetry, spanExporter } = setup(t);
  const failure = new Error('PRIVATE_SENTINEL');
  let executions = 0;
  await telemetry.withRequest(request(), 'mcp', async scope => {
    await assert.rejects(scope.withSemanticPhase('embedding', async headers => {
      executions += 1;
      assert.match(headers.traceparent, /^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/);
      throw failure;
    }), error => error === failure);
    assert.equal(await scope.withSemanticPhase('PRIVATE_SENTINEL', async headers => {
      assert.deepEqual(headers, {});
      return 7;
    }), 7);
    return new Response('ok');
  });
  assert.equal(executions, 1);
  const spans = spanExporter.getFinishedSpans();
  assert.equal(spans.length, 2);
  const phase = spans.find(s => s.name === 'session_search.semantic.embedding');
  assert.equal(phase.status.code, SpanStatusCode.ERROR);
  assert.deepEqual(phase.events, []);
  assert.equal(JSON.stringify(spans.map(s => [s.name, s.attributes, s.status])).includes('PRIVATE_SENTINEL'), false);
});
