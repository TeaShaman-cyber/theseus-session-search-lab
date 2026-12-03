import hashlib
import unittest
from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider
from session_search.local_semantic import RECIPE
from session_search.qdrant_index import QdrantIndex
from session_search.semantic_batch import stage_batch
from tests.test_qdrant_index import FakeCollection, basis


def key(text):
    return hashlib.sha256(text.encode()).hexdigest()


class SemanticBatchTest(unittest.TestCase):
    def setUp(self):
        self.transport = FakeCollection()
        self.index = QdrantIndex(self.transport, NoOpTracerProvider().get_tracer('test'), NoOpMeterProvider().get_meter('test'))
        self.calls = []

    def encode(self, request, *, traceparent=None):
        self.calls.append((request, traceparent))
        return {'recipe': RECIPE, 'vectors': [basis(int(key(t),16)%384) for t in request['texts']]}

    def test_refresh_reuses_exact_text_and_preserves_old_membership(self):
        r=stage_batch(self.index,self.encode,['a','b','a'],'g1')
        self.assertEqual(r,{'status':'STAGED_BATCH','occurrences':3,'distinct':2,'encoded':2,'reused':0})
        r=stage_batch(self.index,self.encode,['b','c','c'],'g2',traceparent='parent')
        self.assertEqual(r,{'status':'STAGED_BATCH','occurrences':3,'distinct':2,'encoded':1,'reused':1})
        self.assertEqual(self.calls[-1],({'recipe':RECIPE,'kind':'document','texts':['c']},'parent'))
        self.assertEqual({x['text_sha'] for x in self.index.search(basis(0),'g1')['candidates']},{key('a'),key('b')})
        self.assertEqual({x['text_sha'] for x in self.index.search(basis(0),'g2')['candidates']},{key('b'),key('c')})
        self.assertEqual(stage_batch(self.index,self.encode,['b','c'],'g2')['encoded'],0)
        self.assertEqual(len(self.calls),2)

    def test_limits_and_prevalidation(self):
        for texts,g in [([], 'g1'),(['x']*129,'g1'),(['a',' '],'g1'),(['a','я'*524289],'g1'),(['a'],'../bad')]:
            with self.assertRaises(ValueError):stage_batch(self.index,self.encode,texts,g)
        self.assertEqual(self.calls,[]);self.assertEqual(self.transport.calls,[])

    def test_batch_byte_and_item_limits(self):
        texts=['я'*300000+'1','я'*300000+'2']+[str(i) for i in range(10)]
        r=stage_batch(self.index,self.encode,texts,'g1')
        self.assertEqual(r['encoded'],12)
        self.assertEqual([t for req,_ in self.calls for t in req['texts']],texts)
        self.assertTrue(all(len(req['texts'])<=8 and sum(len(t.encode()) for t in req['texts'])<=1048576 for req,_ in self.calls))

    def test_malformed_encoder_response_does_not_store(self):
        for response in ({'recipe':'bad','vectors':[basis(0)]},{'recipe':RECIPE,'vectors':[]},{'recipe':RECIPE,'vectors':[basis(0),[0.]*384]}):
            with self.assertRaises(ValueError):stage_batch(self.index,lambda *a,response=response,**kw:response,['a','b'],'g1')
        self.assertEqual(self.transport.points,{})

    def test_interrupted_inference_reuses_first_batch_on_replay(self):
        texts=[str(i) for i in range(10)]
        def fail_second(request,*,traceparent=None):
            if len(self.calls):raise RuntimeError('unavailable')
            return self.encode(request,traceparent=traceparent)
        with self.assertRaises(RuntimeError):stage_batch(self.index,fail_second,texts,'g1')
        self.assertEqual(len(self.transport.points),8)
        self.assertEqual(self.index.search(basis(0),'g1')['candidates'],[])
        r=stage_batch(self.index,self.encode,texts,'g1')
        self.assertEqual((r['reused'],r['encoded']),(8,2))
        self.assertEqual(len(self.index.search(basis(0),'g1',limit=20)['candidates']),10)
