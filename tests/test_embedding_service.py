import json
import unittest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from session_search.embedding_service import EmbeddingService, RECIPE


class FakeEncoder:
    def encode(self,texts,*,query):
        if 'raise-private' in texts:
            raise RuntimeError('private exception payload')
        return [[float(i==(1 if query else 0)) for i in range(384)] for _ in texts]


class EmbeddingServiceTest(unittest.TestCase):
    def setUp(self):
        self.exporter=InMemorySpanExporter(); self.traces=TracerProvider(); self.traces.add_span_processor(SimpleSpanProcessor(self.exporter))
        self.reader=InMemoryMetricReader(); self.metrics=MeterProvider(metric_readers=[self.reader])
        self.addCleanup(self.traces.shutdown);self.addCleanup(self.metrics.shutdown)
        self.service=EmbeddingService(FakeEncoder,self.traces.get_tracer('test'),self.metrics.get_meter('test'))

    def test_batch_and_parent_trace(self):
        p={'recipe':RECIPE,'kind':'query','texts':['private query']}
        r=self.service.execute(p,traceparent='00-'+'a'*32+'-'+'b'*16+'-01')
        self.assertEqual(r,{'recipe':RECIPE,'vectors':[[0.0,1.0]+[0.0]*382]})
        load,span=self.exporter.get_finished_spans()
        self.assertEqual(load.name,'session_search.embedding.load')
        self.assertEqual(span.name,'session_search.embedding.encode')
        self.assertEqual(span.context.trace_id,int('a'*32,16));self.assertEqual(span.parent.span_id,int('b'*16,16))
        self.assertEqual(span.attributes['session_search.embedding.batch_size'],1)
        self.assertEqual(span.attributes['session_search.result_status'],'OK')
        self.assertNotIn('private query',span.to_json())
        data=self.reader.get_metrics_data().to_json()
        self.assertIn('session_search_embedding_duration',data);self.assertNotIn('private query',data)

    def test_failure_does_not_export_exception(self):
        with self.assertRaises(RuntimeError):
            self.service.execute({'recipe':RECIPE,'kind':'document','texts':['raise-private']})
        span=self.exporter.get_finished_spans()[-1]
        self.assertEqual(span.attributes['session_search.result_status'],'ERROR')
        self.assertEqual(span.status.status_code.name,'ERROR');self.assertEqual(len(span.events),0)
        self.assertNotIn('private exception payload',span.to_json());self.assertNotIn('raise-private',span.to_json())

    def test_reject_invalid_request_before_encode(self):
        for p in ({'recipe':'wrong','kind':'query','texts':['private']},{'recipe':RECIPE,'kind':'wrong','texts':['private']},{'recipe':RECIPE,'kind':'query','texts':[]},{'recipe':RECIPE,'kind':'query','texts':['x']*9},{'recipe':RECIPE,'kind':'document','texts':['x'*1048577]},{'recipe':RECIPE,'kind':'query','texts':['private'],'extra':'private'}):
            with self.assertRaises(ValueError):self.service.execute(p)
        for span in self.exporter.get_finished_spans()[1:]:
            self.assertEqual(span.attributes['session_search.error_class'],'validation');self.assertNotIn('private',span.to_json())

    def test_invalid_encoder_output_rejected(self):
        self.service.encoder.encode=lambda texts,query:[[0.0]*384]
        with self.assertRaises(ValueError):self.service.execute({'recipe':RECIPE,'kind':'document','texts':['private']})
        self.assertEqual(self.exporter.get_finished_spans()[-1].attributes['session_search.error_class'],'internal')

    def test_wire_export_and_resource_identity(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from unittest.mock import patch
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
        from session_search.embedding_telemetry import telemetry_from_env
        received=[]
        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path,self.headers.get('authorization'),self.rfile.read(int(self.headers['content-length']))))
                self.send_response(200);self.end_headers()
            def log_message(self,*args):
                pass
        with ThreadingHTTPServer(('127.0.0.1',0),Receiver) as server:
            worker=Thread(target=server.serve_forever,daemon=True);worker.start()
            try:
                env={'OTEL_EXPORTER_OTLP_ENDPOINT':f'http://127.0.0.1:{server.server_port}','OTEL_EXPORTER_OTLP_HEADERS':'authorization=Bearer%20synthetic-token','SESSION_SEARCH_ENVIRONMENT':'azure-test','SESSION_SEARCH_SERVICE_VERSION':'test-v1'}
                with patch.dict('os.environ',env,clear=True):
                    telemetry=telemetry_from_env(backend='azure')
                    try:
                        service=EmbeddingService(FakeEncoder,telemetry.tracer,telemetry.meter)
                        service.execute({'recipe':RECIPE,'kind':'document','texts':['private-input-marker']},traceparent='00-'+'a'*32+'-'+'b'*16+'-01')
                        with self.assertRaises(RuntimeError):
                            service.execute({'recipe':RECIPE,'kind':'document','texts':['raise-private']})
                        self.assertTrue(telemetry.flush())
                    finally:
                        telemetry.shutdown()
            finally:
                server.shutdown();worker.join()
        self.assertEqual({p for p,_,_ in received},{'/v1/traces','/v1/metrics'})
        traces=[]; names=set()
        for path,auth,body in received:
            self.assertEqual(auth,'Bearer synthetic-token')
            for private in (b'private-input-marker',b'raise-private',b'private exception payload',b'synthetic-token'):
                self.assertNotIn(private,body)
            if path=='/v1/traces':
                req=ExportTraceServiceRequest.FromString(body)
                for rs in req.resource_spans:
                    attrs={a.key:a.value.string_value for a in rs.resource.attributes}
                    self.assertEqual(attrs['service.name'],'session-search-embedding')
                    self.assertEqual(attrs['deployment.environment.name'],'azure-test')
                    self.assertEqual(attrs['session_search.embedding.backend'],'azure')
                    traces.extend(s for scope in rs.scope_spans for s in scope.spans)
            else:
                req=ExportMetricsServiceRequest.FromString(body)
                names.update(m.name for rm in req.resource_metrics for scope in rm.scope_metrics for m in scope.metrics)
        self.assertEqual(len(traces),3)
        self.assertEqual(sum(s.trace_id==bytes.fromhex('a'*32) and s.parent_span_id==bytes.fromhex('b'*16) for s in traces),1)
        self.assertEqual(names,{'session_search_embedding_operations','session_search_embedding_duration','session_search_embedding_texts'})

    def test_invalid_parent_and_resource(self):
        from session_search.embedding_telemetry import EmbeddingTelemetry
        self.service.execute({'recipe':RECIPE,'kind':'query','texts':['x']},traceparent='private-parent')
        self.assertIsNone(self.exporter.get_finished_spans()[-1].parent)
        with self.assertRaises(ValueError):
            EmbeddingTelemetry(environment='candidate',version='test',backend='unexpected')
        with self.assertRaises(ValueError):
            EmbeddingTelemetry(environment='bad label',version='test',backend='azure')

    def test_load_failure_and_disabled_export(self):
        from unittest.mock import patch
        from session_search.embedding_telemetry import telemetry_from_env
        def fail():
            raise RuntimeError('private-load-error')
        with self.assertRaises(RuntimeError):
            EmbeddingService(fail,self.traces.get_tracer('test'),self.metrics.get_meter('test'))
        span=self.exporter.get_finished_spans()[-1]
        self.assertEqual(span.name,'session_search.embedding.load')
        self.assertEqual(span.attributes['session_search.result_status'],'ERROR')
        self.assertNotIn('private-load-error',span.to_json())
        with patch.dict('os.environ',{},clear=True):
            telemetry=telemetry_from_env(backend='local')
            try:
                service=EmbeddingService(FakeEncoder,telemetry.tracer,telemetry.meter)
                self.assertEqual(len(service.execute({'recipe':RECIPE,'kind':'document','texts':['x']})['vectors']),1)
                self.assertTrue(telemetry.flush())
            finally:
                telemetry.shutdown()

    def test_wrong_vector_roster(self):
        self.service.encoder.encode=lambda texts,query:[]
        with self.assertRaisesRegex(ValueError,'VECTOR_ROSTER'):
            self.service.execute({'recipe':RECIPE,'kind':'query','texts':['x']})

    def test_return_canonical_fp32_values(self):
        import math
        import struct
        raw=[math.sqrt(0.5),math.sqrt(0.5)]+[0.0]*382
        self.service.encoder.encode=lambda texts,query:[raw]
        got=self.service.execute({'recipe':RECIPE,'kind':'document','texts':['x']})['vectors'][0]
        self.assertEqual(got,list(struct.unpack('<384f',struct.pack('<384f',*raw))))

    def test_google_backend_resource(self):
        from session_search.embedding_telemetry import EmbeddingTelemetry
        telemetry=EmbeddingTelemetry(environment='google-test',version='test',backend='google-cloud',trace_exporter=self.exporter)
        try:
            service=EmbeddingService(FakeEncoder,telemetry.tracer,telemetry.meter)
            service.execute({'recipe':RECIPE,'kind':'document','texts':['x']})
            self.assertTrue(telemetry.flush())
            self.assertEqual(self.exporter.get_finished_spans()[-1].resource.attributes['session_search.embedding.backend'],'google-cloud')
        finally:
            telemetry.shutdown()
