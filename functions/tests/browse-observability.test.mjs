import test from 'node:test';
import assert from 'node:assert/strict';
import { SpanStatusCode } from '@opentelemetry/api';
import { InMemoryMetricExporter, AggregationTemporality } from '@opentelemetry/sdk-metrics';
import { InMemorySpanExporter } from '@opentelemetry/sdk-trace';
import { createTelemetryRuntime } from '../telemetry.mjs';
import { makeRouterHandler } from '../router/handler.mjs';

const shard = { shard_id: 'chatgpt-0001', provider: 'chatgpt', generation_id: 'a'.repeat(64), state: 'READY', url: 'https://shard.test/search' };
const input = { session_id: 'PRIVATE_SESSION_SENTINEL', shard_id: shard.shard_id, generation_id: shard.generation_id };
const request = (args = input) => new Request('https://router.test/mcp', {
  method: 'POST', headers: { authorization: 'Bearer router-test', 'content-type': 'application/json' },
  body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'session_browse', arguments: args } }),
});
const page = { ...input, provider: shard.provider, generation_binding: 'router_pinned_v1',
  status: 'OK', session_title: 'PRIVATE_TITLE_SENTINEL', session_coverage: 'PARTIAL_SESSION_SLICE',
  messages: [{ ordinal: 0, message_id: 'm1', text: 'PRIVATE_TEXT_SENTINEL', text_offset: 0,
    text_total_chars: 21, complete_message: true }], has_more: false, next_position: null };

function setup(t, fetchImpl, catalog = [shard]) {
  const spanExporter = new InMemorySpanExporter();
  const metricExporter = new InMemoryMetricExporter(AggregationTemporality.CUMULATIVE);
  const telemetry = createTelemetryRuntime({ serviceName: 'synthetic', traceExporter: spanExporter, metricExporter });
  t.after(() => telemetry.shutdown());
  const router = makeRouterHandler({ catalog, telemetry, fetchImpl, shardTimeoutMs: 20,
    authToken: 'router-test', shardAuthToken: 'shard-test' });
  return { router, spanExporter, metricExporter };
}

for (const [name, fetchImpl, status, reason, errorClass] of [
  ['success', async () => Response.json(page), 'OK', null, 'none'],
  ['upstream failure', async () => new Response(null, { status: 503 }), 'BLOCKED', 'QUERY_FAILED', 'upstream'],
  ['timeout', () => new Promise(() => {}), 'BLOCKED', 'TIMEOUT', 'timeout'],
  ['wrong generation', async () => Response.json({ ...page, generation_id: 'b'.repeat(64) }), 'BLOCKED', 'STALE_GENERATION', 'upstream'],
]) {
  test('browse dispatch ' + name + ' has correct telemetry', async t => {
    const { router, spanExporter, metricExporter } = setup(t, fetchImpl);
    const result = (await (await router.fetch(request())).json()).result.structuredContent;
    assert.equal(result.status, status);
    if (reason) assert.equal(result.unavailable_shards[0].reason, reason);
    const spans = spanExporter.getFinishedSpans();
    const dispatch = spans.find(s => s.name === 'session_search.shard_dispatch');
    const parent = spans.find(s => s.name === 'session_search.mcp');
    assert.equal(dispatch.status.code, status === 'OK' ? SpanStatusCode.OK : SpanStatusCode.ERROR);
    assert.equal(dispatch.attributes['session_search.error_class'], errorClass);
    assert.equal(dispatch.attributes['session_search.result_status'], status);
    assert.equal(parent.attributes['session_search.result_status'], status);
    assert.equal(dispatch.spanContext().traceId, parent.spanContext().traceId);
    assert.equal(dispatch.parentSpanContext.spanId, parent.spanContext().spanId);
    const metrics = metricExporter.getMetrics().at(-1).scopeMetrics.flatMap(s => s.metrics);
    const counter = metrics.find(m => m.descriptor.name === 'session_search_shard_dispatches');
    assert.equal(counter.dataPoints.length, 1);
    assert.equal(counter.dataPoints[0].attributes.route, 'browse');
    assert.equal(counter.dataPoints[0].attributes.error_class, errorClass);
    const serialized = JSON.stringify({ attributes: spans.map(s => s.attributes), metrics });
    assert.equal(serialized.includes('PRIVATE_'), false);
    assert.equal(JSON.stringify(metrics).includes(parent.attributes['session_search.request_ref']), false);
  });
}

for (const [name, catalog, fetchImpl, status] of [
  ['success', [shard], async () => Response.json(page), 'OK'],
  ['transport error', [shard], async () => new Response(null, { status: 503 }), 'BLOCKED'],
  ['pre-dispatch missing shard', [], () => assert.fail('must not dispatch'), 'BLOCKED'],
]) {
  test('browse response correlation: ' + name, async t => {
    const { router, spanExporter } = setup(t, fetchImpl, catalog);
    const refs = [];
    for (let i = 0; i < 2; i++) {
      const result = (await (await router.fetch(request())).json()).result;
      assert.equal(result.structuredContent.status, status);
      const ref = result.structuredContent.request_ref;
      assert.match(ref, /^[0-9a-f]{32}$/);
      assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
      const parent = spanExporter.getFinishedSpans().find(s => s.attributes['session_search.request_ref'] === ref);
      assert.equal(parent?.name, 'session_search.mcp');
      refs.push(ref);
    }
    assert.notEqual(refs[0], refs[1]);
  });
}
