"""Native OTLP/HTTP telemetry; deployment credentials remain operator-owned."""
import os
import re

from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


class EmbeddingTelemetry:
    def __init__(self, *, environment, version, backend, trace_exporter=None, metric_reader=None):
        if backend not in ('azure', 'google-cloud', 'local') or not all(isinstance(x, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}', x) for x in (environment, version)):
            raise ValueError('TELEMETRY_RESOURCE')
        resource = Resource({'service.name': 'session-search-embedding', 'service.version': version,
                             'deployment.environment.name': environment, 'session_search.embedding.backend': backend,
                             'session_search.embedding.model': 'USER2-small'})
        self.traces = TracerProvider(resource=resource)
        self.metrics = MeterProvider(resource=resource, metric_readers=[metric_reader] if metric_reader else [])
        if trace_exporter:
            self.traces.add_span_processor(BatchSpanProcessor(trace_exporter, max_queue_size=256, max_export_batch_size=64, schedule_delay_millis=1000, export_timeout_millis=2000))
        self.tracer = self.traces.get_tracer('session_search.embedding')
        self.meter = self.metrics.get_meter('session_search.embedding')

    def flush(self):
        trace_ok = self.traces.force_flush(timeout_millis=2000)
        metric_ok = self.metrics.force_flush(timeout_millis=2000)
        return trace_ok and metric_ok

    def shutdown(self):
        self.traces.shutdown()
        self.metrics.shutdown(timeout_millis=2000)


def telemetry_from_env(*, backend):
    options = dict(environment=os.environ.get('SESSION_SEARCH_ENVIRONMENT', 'candidate'),
                   version=os.environ.get('SESSION_SEARCH_SERVICE_VERSION', 'unknown'), backend=backend)
    if not os.environ.get('OTEL_EXPORTER_OTLP_ENDPOINT'):
        return EmbeddingTelemetry(**options)
    # Native exporter handles standard OTLP environment variables and secret headers.
    return EmbeddingTelemetry(**options, trace_exporter=OTLPSpanExporter(timeout=2),
                              metric_reader=PeriodicExportingMetricReader(OTLPMetricExporter(timeout=2), export_interval_millis=60000, export_timeout_millis=2000))
