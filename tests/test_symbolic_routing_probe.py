import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/022-symbolic-routing'
sys.path.insert(0,str(P))
from routing_probe import scope_tokens, route

class RoutingTest(unittest.TestCase):
    def test_exact_token_boundary(self):
        docs={'a':'R7 epoch 42','b':'R70 epoch 42','c':'R7 epoch 420','d':'R7 epoch 42 unrelated'}
        r=route(('r7','42'),docs,['b','c','d','a'],['b'],3)
        self.assertEqual(r['candidates'],['d','a'])
        self.assertEqual(r['scope'],'LITERAL_MATCH_ONLY')
        self.assertEqual(r['evidence'],'UNADJUDICATED')
    def test_unknown_scope_dense_discovery(self):
        r=route((),{'a':'alpha','b':'beta'},['a'],['b'],3)
        self.assertEqual(r['candidates'],['b'])
        self.assertEqual(r['scope'],'UNRESOLVED')
    def test_partial_and_stale_fail_closed(self):
        for state in ('PARTIAL','STALE','UNKNOWN'):
            r=route(('r7',),{'a':'R7'},['a'],['a'],3,coverage=state)
            self.assertEqual(r['candidates'],[])
            self.assertEqual(r['status'],state)
    def test_no_scope_match_is_not_absence(self):
        r=route(('r7',),{'a':'R70'},['a'],['a'],3)
        self.assertEqual(r['candidates'],[])
        self.assertEqual(r['status'],'SCOPE_NOT_OBSERVED')
        self.assertEqual(r['evidence'],'UNADJUDICATED')
    def test_dense_unavailable_is_degraded(self):
        r=route((),{'a':'alpha'},['a'],None,3)
        self.assertEqual(r['status'],'DEGRADED')
        self.assertEqual(r['candidates'],['a'])
    def test_tokens(self):
        self.assertEqual(scope_tokens('R7 epoch 42, версия 2.7'),('r7','42','2.7'))
        self.assertEqual(scope_tokens('What happened in the latest attempt?'),())
    def test_duplicate_and_budget(self):
        r=route(('r7',),{'a':'R7','b':'R7'},['a','a','b'],None,1)
        self.assertEqual(r['candidates'],['a'])

    def test_exact_archive(self):
        import hashlib
        import json
        from routing_probe import run
        raw=(P/'result.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), 'dc668b0280ef0bc61322f79d161c38ef6a9e89cb3c5088ffc9275e10253762ab')
        self.assertEqual(run(),json.loads(raw))
