import copy
import hashlib
import unittest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from session_search.qdrant_index import QdrantIndex, point_id


def key(s):
    return hashlib.sha256(s.encode()).hexdigest()


def basis(i):
    return [float(j == i) for j in range(384)]


class FakeCollection:
    def __init__(self):
        self.points = {}
        self.calls = []
        self.params = {'replication_factor':1,'write_consistency_factor':1,'vectors':{'size':384,'distance':'Dot'}}
        self.scroll_cap = None

    def __call__(self, method, path, body):
        self.calls.append((method, path, copy.deepcopy(body)))
        if path == '':
            return {'config':{'params':copy.deepcopy(self.params)},'payload_schema':{'generations':{'data_type':'keyword'}}}
        if path == '/points?consistency=all':
            return [copy.deepcopy(self.points[i]) for i in body['ids'] if i in self.points]
        if path == '/points?wait=true&ordering=strong':
            self.points.update({p['id']:copy.deepcopy(p) for p in body['points']})
            return {'status':'completed'}
        if path == '/points/payload?wait=true&ordering=strong':
            for i in body['points']:
                self.points[i]['payload'].update(body['payload'])
            return {'status':'completed'}
        if path == '/points/query?consistency=all':
            assert body['params'] == {'exact':True,'quantization':{'ignore':True}}
            g = body['filter']['must'][0]['match']['value']
            rows = [dict(copy.deepcopy(p),score=sum(a*b for a,b in zip(p['vector'],body['query'],strict=True))) for p in self.points.values() if g in p['payload']['generations']]
            return {'points':sorted(rows,key=lambda r:-r['score'])[:body['limit']]}
        if path == '/points/scroll?consistency=all':
            assert body['with_payload'] is True and body['with_vector'] is False
            g = body['filter']['must'][0]['match']['value']
            rows = sorted(
                [copy.deepcopy(p) for p in self.points.values() if g in p['payload']['generations']],
                key=lambda p:p['id'],
            )
            offset = body.get('offset')
            if offset is not None:
                rows = [p for p in rows if p['id'] > offset]
            limit = body['limit'] if self.scroll_cap is None else min(body['limit'], self.scroll_cap)
            page = rows[:limit]
            for point in page:
                point.pop('vector', None)
            next_offset = page[-1]['id'] if len(rows) > len(page) else None
            return {'points':page,'next_page_offset':next_offset}
        raise AssertionError(path)


class QdrantIndexTest(unittest.TestCase):
    def setUp(self):
        self.transport=FakeCollection();self.exporter=InMemorySpanExporter();traces=TracerProvider();traces.add_span_processor(SimpleSpanProcessor(self.exporter));self.addCleanup(traces.shutdown)
        self.reader=InMemoryMetricReader();meters=MeterProvider(metric_readers=[self.reader]);self.addCleanup(meters.shutdown)
        self.index=QdrantIndex(self.transport,traces.get_tracer('test'),meters.get_meter('test'))

    def test_sanitized_qdrant_http_status_is_preserved(self):
        def denied(method, path, body):
            raise RuntimeError('QDRANT_HTTP_403')

        self.index.transport = denied
        with self.assertRaisesRegex(RuntimeError, '^QDRANT_HTTP_403$'):
            self.index.members('a' * 64)

    def test_content_reuse_and_generation_isolation(self):
        a,b,c=map(key,('a','b','c'))
        self.assertEqual(self.index.store({a:basis(0),b:basis(1)}),{'inserted':2,'reused':0})
        self.index.attach([a,b],'g1')
        self.assertEqual(self.index.store({a:basis(0),c:basis(2)}),{'inserted':1,'reused':1})
        self.index.attach([a,c],'g2')
        before=copy.deepcopy(self.transport.points)
        self.index.attach([a,c],'g2')
        self.assertEqual(self.transport.points,before)
        self.assertEqual(set(self.index.fetch([a,b,c])),{a,b,c})
        self.assertEqual({r['text_sha'] for r in self.index.search(basis(0),'g1',limit=2)['candidates']},{a,b})
        result=self.index.search(basis(0),'g2',limit=2)
        self.assertEqual(result['evidence_status'],'UNADJUDICATED')
        self.assertEqual([r['text_sha'] for r in result['candidates']],[a,c])
        self.assertEqual(len(self.transport.points),3)

    def test_exact_search_can_return_fifty_candidates(self):
        points = {key(str(i)): basis(i) for i in range(56)}
        self.index.store(points)
        self.index.attach(list(points), 'g1')
        result = self.index.search(basis(0), 'g1', limit=50)
        self.assertEqual(len(result['candidates']), 50)
        self.assertEqual(result['candidates'][0], {'text_sha': key('0'), 'score': 1.0})
        self.assertEqual(len({r['text_sha'] for r in result['candidates']}), 50)
        with self.assertRaisesRegex(ValueError, 'RESULT_LIMIT_INVALID'):
            self.index.search(basis(0), 'g1', limit=51)

    def test_generation_membership_scroll_is_exact_and_vectorless(self):
        a,b,c=map(key,('a','b','c'))
        self.index.store({a:basis(0),b:basis(1),c:basis(2)})
        self.index.attach([a,b],'g1');self.index.attach([b,c],'g2')
        self.transport.scroll_cap=1
        self.assertEqual(self.index.members('g1'),sorted([a,b]))
        self.assertEqual(self.index.members('g2'),sorted([b,c]))
        scroll=[call for call in self.transport.calls if call[1]=='/points/scroll?consistency=all']
        self.assertGreaterEqual(len(scroll),4)
        self.assertTrue(all(call[2]['with_vector'] is False for call in scroll))
        self.transport.points[point_id(a)]['payload']['recipe']='wrong'
        with self.assertRaisesRegex(ValueError,'RECIPE_MISMATCH'):
            self.index.members('g1')

    def test_immutable_vector_conflict(self):
        a=key('a');self.index.store({a:basis(0)})
        with self.assertRaisesRegex(ValueError,'VECTOR_CONFLICT'):
            self.index.store({a:basis(1)})
        self.assertEqual(self.index.fetch([a])[a],basis(0))

    def test_missing_membership_and_bad_inputs(self):
        a=key('a')
        with self.assertRaisesRegex(ValueError,'MISSING_VECTOR'):
            self.index.attach([a],'g1')
        for fn in (lambda:self.index.fetch(['bad']),lambda:self.index.fetch([a,a]),lambda:self.index.store({a:[0.]*384}),lambda:self.index.search(basis(0),'../bad'),lambda:self.index.search(basis(0),'g1',limit=51)):
            with self.assertRaises(ValueError):fn()
        self.assertFalse(self.transport.points)

    def test_readback_rejects_bad_vector_and_membership(self):
        a=key('a');self.index.store({a:basis(0)});self.index.attach([a],'g1')
        p=self.transport.points[point_id(a)];p['vector']=basis(1)
        with self.assertRaisesRegex(ValueError,'VECTOR_DIGEST'):self.index.fetch([a])
        p['vector']=basis(0)
        self.index.transport=lambda *args: self.transport(*args) if args[1]=='' else {'points':[dict(p,score=1.0)]}
        with self.assertRaisesRegex(ValueError,'GENERATION_MISMATCH'):self.index.search(basis(0),'g2')

    def test_query_checks_score_and_no_absence_claim(self):
        a=key('a');self.index.store({a:basis(0)});self.index.attach([a],'g1')
        self.assertEqual(self.index.search(basis(0),'empty')['candidates'],[])
        p=self.transport.points[point_id(a)]
        self.index.transport=lambda *args: self.transport(*args) if args[1]=='' else {'points':[dict(p,score=0.5)]}
        with self.assertRaisesRegex(ValueError,'SCORE_MISMATCH'):self.index.search(basis(0),'g1')

    def test_observability_excludes_private_keys_and_errors(self):
        a=key('private synthetic text');self.index.store({a:basis(0)});self.index.attach([a],'g1')
        traceparent='00-'+'a'*32+'-'+'b'*16+'-01'
        self.index.search(basis(0),'g1',traceparent=traceparent)
        span=self.exporter.get_finished_spans()[-1];self.assertEqual(span.context.trace_id,int('a'*32,16));self.assertEqual(span.parent.span_id,int('b'*16,16));self.assertEqual(span.name,'session_search.qdrant.search')
        self.assertEqual(self.index.members('g1',traceparent=traceparent),[a])
        span=self.exporter.get_finished_spans()[-1];self.assertEqual(span.name,'session_search.qdrant.members')
        def fail(*args):raise RuntimeError('private provider response')
        self.index.transport=fail
        with self.assertRaisesRegex(RuntimeError,'QDRANT_TRANSPORT'):self.index.fetch([a])
        span=self.exporter.get_finished_spans()[-1];self.assertEqual(span.status.status_code.name,'ERROR');self.assertEqual(len(span.events),0)
        data=''.join(s.to_json() for s in self.exporter.get_finished_spans())+self.reader.get_metrics_data().to_json()
        self.assertNotIn(a,data);self.assertNotIn('private provider response',data);self.assertIn('session_search_qdrant_duration',data)

    def test_write_ack_without_readback_fails(self):
        a=key('a');original=self.transport
        self.index.transport=lambda method,path,body: {'status':'completed'} if path=='/points?wait=true&ordering=strong' else original(method,path,body)
        with self.assertRaisesRegex(ValueError,'STORE_READBACK'):
            self.index.store({a:basis(0)})
        self.assertEqual(self.index.fetch([a]),{})

    def test_failed_membership_write_is_not_reported_success(self):
        a=key('a');self.index.store({a:basis(0)});original=self.transport
        self.index.transport=lambda method,path,body: {'status':'acknowledged'} if path=='/points/payload?wait=true&ordering=strong' else original(method,path,body)
        with self.assertRaisesRegex(ValueError,'WRITE_NOT_COMPLETED'):
            self.index.attach([a],'g1')
        self.assertEqual(self.index.search(basis(0),'g1')['candidates'],[])

    def test_duplicate_results_and_wrong_recipe_rejected(self):
        a=key('a');self.index.store({a:basis(0)});self.index.attach([a],'g1');p=self.transport.points[point_id(a)]
        self.index.transport=lambda *args: self.transport(*args) if args[1]=='' else {'points':[dict(p,score=1.),dict(p,score=1.)]}
        with self.assertRaisesRegex(ValueError,'RESULT_ROSTER'):self.index.search(basis(0),'g1')
        p['payload']['recipe']='different'
        self.index.transport=lambda *args: self.transport(*args) if args[1]=='' else [p]
        with self.assertRaisesRegex(ValueError,'RECIPE_MISMATCH'):self.index.fetch([a])

    def test_generation_cap_rejects_before_mutation(self):
        a=key('a');self.index.store({a:basis(0)});p=self.transport.points[point_id(a)];p['payload']['generations']=[f'g{i:02}' for i in range(64)]
        before=copy.deepcopy(p)
        with self.assertRaisesRegex(ValueError,'GENERATION_ROSTER'):self.index.attach([a],'new')
        self.assertEqual(p,before)

    def test_collection_contract_rejects_replicated_or_incompatible_storage(self):
        a=key('a')
        for name,value in [('replication_factor',2),('write_consistency_factor',2),('vectors',{'size':384,'distance':'Cosine'}),('vectors',{'size':384,'distance':'Dot','datatype':'float16'})]:
            previous=self.transport.params[name];self.transport.params[name]=value
            with self.assertRaisesRegex(ValueError,'COLLECTION_CONFIG'):
                self.index.store({a:basis(0)})
            self.assertFalse(self.transport.points)
            self.transport.params[name]=previous
        self.index.store({a:basis(0)});self.index.attach([a],'g1')
        self.transport.params['replication_factor']=2
        for fn in (lambda:self.index.fetch([a]),lambda:self.index.attach([a],'g2'),lambda:self.index.search(basis(0),'g1')):
            with self.assertRaisesRegex(ValueError,'COLLECTION_CONFIG'):fn()
        self.assertEqual(self.transport.points[point_id(a)]['payload']['generations'],['g1'])

    def test_missing_collection_config_fails_closed(self):
        self.index.transport=lambda *args:{}
        with self.assertRaisesRegex(ValueError,'COLLECTION_CONFIG'):self.index.fetch([key('a')])
