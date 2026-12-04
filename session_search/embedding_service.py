"""Bounded shared USER2 batch execution, independent of transport and corpus."""
from contextlib import contextmanager
import time
import struct
from itertools import islice

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from .local_semantic import RECIPE, vector_blob, require
from .user2_windows import WINDOW_RECIPE, body_intervals, plan_stream_document

MAX_BATCH = 8
MAX_BYTES = 1048576


def parent_context(traceparent):
    if not isinstance(traceparent, str) or len(traceparent) > 128:
        return Context()
    extracted = TraceContextTextMapPropagator().extract({'traceparent': traceparent}, context=Context())
    parent = trace.get_current_span(extracted).get_span_context()
    if not parent.is_valid:
        return Context()
    # No baggage, arbitrary tracestate or incoming resource attributes.
    return trace.set_span_in_context(trace.NonRecordingSpan(parent), Context())


def checked_batch(payload):
    if not isinstance(payload, dict) or set(payload) != {'recipe', 'kind', 'texts'}:
        raise ValueError('BATCH_SCHEMA')
    if payload['recipe'] != RECIPE:
        raise ValueError('RECIPE_MISMATCH')
    kind = payload['kind']
    if kind not in ('query', 'document'):
        raise ValueError('BATCH_KIND')
    texts = payload['texts']
    if not isinstance(texts, list) or not 1 <= len(texts) <= MAX_BATCH:
        raise ValueError('BATCH_SIZE')
    if not all(isinstance(t, str) and t.strip() and len(t) <= MAX_BYTES for t in texts):
        raise ValueError('BATCH_TEXT')
    if sum(len(t.encode('utf-8')) for t in texts) > MAX_BYTES:
        raise ValueError('BATCH_BYTES')
    return kind, texts


def checked_embedding_request(payload):
    if isinstance(payload, dict) and payload.get('recipe') == WINDOW_RECIPE:
        kind, texts = checked_batch({**payload, 'recipe': RECIPE})
        require(kind == 'document' and len(texts) == 1, 'WINDOW_REQUEST_SIZE')
        return kind, texts
    return checked_batch(payload)


def checked_window_response(result):
    require(isinstance(result, dict) and set(result) == {'recipe', 'token_count', 'windows'}, 'ENCODER_RESPONSE')
    require(result['recipe'] == WINDOW_RECIPE, 'RECIPE_MISMATCH')
    intervals = body_intervals(result['token_count'])
    rows = result['windows']
    require(isinstance(rows, list) and len(rows) == len(intervals), 'WINDOW_ROSTER')
    canonical = []
    for row, (start, end) in zip(rows, intervals, strict=True):
        require(isinstance(row, dict) and set(row) == {'start', 'end', 'vector'} and
                type(row['start']) is int and type(row['end']) is int and
                (row['start'], row['end']) == (start, end), 'WINDOW_ROSTER')
        canonical.append({'start': start, 'end': end, 'vector': list(struct.unpack('<384f', vector_blob(row['vector'])))})
    return {'recipe': WINDOW_RECIPE, 'token_count': result['token_count'], 'windows': canonical}


def _encode_window_document(encoder, text):
    plan = plan_stream_document(encoder.tokenizer, text)
    recipe, rows = encoder.encode_window_stream(text)
    require(recipe == WINDOW_RECIPE, 'RECIPE_MISMATCH')
    # Consume at most the independently planned roster plus one sentinel.
    return checked_window_response({'recipe': recipe, 'token_count': plan[-1].end,
                                    'windows': list(islice(rows, len(plan) + 1))})


class EmbeddingService:
    def __init__(self, encoder_factory, tracer, meter):
        self.tracer = tracer
        self.requests = meter.create_counter('session_search_embedding_operations', unit='1')
        self.duration = meter.create_histogram('session_search_embedding_duration', unit='s')
        self.texts = meter.create_counter('session_search_embedding_texts', unit='1')
        with self.observe('load'):
            self.encoder = encoder_factory()

    @contextmanager
    def observe(self, operation, traceparent=None):
        started = time.monotonic()
        outcome = {'kind': 'none', 'status': 'ERROR', 'error': 'internal', 'count': 0}
        with self.tracer.start_as_current_span(
            'session_search.embedding.' + operation,
            context=parent_context(traceparent),
            record_exception=False, set_status_on_exception=False,
            kind=trace.SpanKind.SERVER if operation == 'encode' else trace.SpanKind.INTERNAL,
            attributes={'session_search.embedding.operation': operation},
        ) as span:
            try:
                yield outcome
                outcome['status'] = 'OK'
                outcome['error'] = 'none'
            finally:
                span.set_attributes({
                    'session_search.embedding.kind': outcome['kind'],
                    'session_search.embedding.batch_size': outcome['count'],
                    'session_search.result_status': outcome['status'],
                    'session_search.error_class': outcome['error'],
                })
                span.set_status(trace.StatusCode.OK if outcome['status'] == 'OK' else trace.StatusCode.ERROR)
                attrs = {'operation': operation, 'kind': outcome['kind'], 'result_status': outcome['status'], 'error_class': outcome['error']}
                self.requests.add(1, attrs)
                self.duration.record(time.monotonic() - started, attrs)
                if outcome['status'] == 'OK' and outcome['count']:
                    self.texts.add(outcome['count'], attrs)

    def execute(self, payload, *, traceparent=None):
        with self.observe('encode', traceparent) as outcome:
            outcome['error'] = 'validation'
            kind, texts = checked_embedding_request(payload)
            outcome.update(kind=kind, count=len(texts), error='internal')
            if payload['recipe'] == WINDOW_RECIPE:
                return _encode_window_document(self.encoder, texts[0])
            vectors = self.encoder.encode(texts, query=kind == 'query')
            if len(vectors) != len(texts):
                raise ValueError('VECTOR_ROSTER')
            canonical = [list(struct.unpack('<384f', vector_blob(vector))) for vector in vectors]
            return {'recipe': RECIPE, 'vectors': canonical}
