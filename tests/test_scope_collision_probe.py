import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/023-scope-collisions'
sys.path.insert(0,str(P))
from scope_probe import resolve_scope, fixture, run

class ScopeTest(unittest.TestCase):
    def test_scope_and_currentness(self):
        cases={c['id']:c for c in fixture()}
        self.assertEqual(resolve_scope(cases['reused']),('VERIFIED','reused-selected'))
        self.assertEqual(resolve_scope(cases['stale']),('STALE',None))
        self.assertEqual(resolve_scope(cases['partial']),('PARTIAL',None))
        self.assertEqual(resolve_scope(cases['ambiguous']),('UNRESOLVED',None))
    def test_component_mismatch(self):
        c=fixture()[0];c['scope']['component']='different'
        self.assertEqual(resolve_scope(c),('UNRESOLVED',None))
    def test_native_scope_and_provenance(self):
        r=run();cases={c['id']:c for c in r['cases']}
        self.assertEqual(cases['identical']['native']['wrong_scope'],0)
        self.assertTrue(cases['identical']['native']['complete'])
        self.assertTrue(cases['starved']['native']['complete'])
        self.assertFalse(cases['starved']['typed_post']['complete'])
        for c in cases.values():
            self.assertTrue(c['native']['source_readback'])
        for key in ('stale','partial','ambiguous'):
            self.assertEqual(cases[key]['native']['ids'],[])
        self.assertEqual(cases['missing']['native']['ids'],[])

    def test_equal_text_keeps_distinct_occurrences(self):
        c=next(c for c in run()['cases'] if c['id']=='identical')
        self.assertEqual(c['cross_session_exact_groups'],2)
        self.assertEqual(c['native']['readback_count'],2)
        self.assertEqual(c['native']['wrong_scope'],0)

    def test_unknown_scope_not_counted_as_known_mismatch(self):
        c=next(c for c in run()['cases'] if c['id']=='ambiguous')
        self.assertGreater(len(c['literal']['ids']),0)
        self.assertEqual(c['literal']['wrong_scope'],0)
        self.assertEqual(c['native']['status'],'UNRESOLVED')

    def test_exact_archive(self):
        import hashlib
        import json
        raw=(P/'result.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), 'f99da355ac0bc365b040b26b0a519077540e8187dd1189a0e0fa4037b90412bf')
        self.assertEqual(run(),json.loads(raw))
