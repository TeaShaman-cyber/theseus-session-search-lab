import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/024-session-discovery'
sys.path.insert(0,str(P))
from discovery_probe import rank_sessions, plan, pack, run, BYTE_CAP, wire

class DiscoveryTest(unittest.TestCase):
    def test_vote_once_per_group_not_occurrence(self):
        groups=[{'text':'a','occurrences':[{'session_id':'a','message_id':str(i)} for i in range(10)]+[{'session_id':'b','message_id':'b1'}]}, {'text':'b','occurrences':[{'session_id':'b','message_id':'b2'}]}]
        self.assertEqual(rank_sessions(groups),['b','a'])
    def test_coverage_guard(self):
        groups=[{'text':'a','occurrences':[{'session_id':'a','message_id':'a1'}]}]
        for state in ('PARTIAL','STALE','UNKNOWN'):
            self.assertEqual(plan(groups,2,state)['sessions'],[])
            self.assertEqual(plan(groups,2,state)['status'],state)
        self.assertEqual(plan(groups,2,'VERIFIED')['status'],'CANDIDATES_ONLY')
    def test_empty_not_absence(self):
        self.assertEqual(plan([],2,'VERIFIED')['status'],'NO_CANDIDATE_OBSERVED')
    def test_pack_keeps_source_identity_and_whole_rows(self):
        rows=[{'text':'т'*3000,'occurrences':[{'session_id':'s','message_id':'a'}]}, {'text':'ok','occurrences':[{'session_id':'a','message_id':'b'},{'session_id':'b','message_id':'c'}]}]
        out=pack(rows)
        self.assertLessEqual(len(wire(out)),BYTE_CAP)
        self.assertEqual(len(out),1)
        self.assertEqual(len(out[0]['occurrences']),2)
    def test_replay_is_bounded_and_readback(self):
        r=run()
        self.assertEqual(len(r['cases']),18)
        for c in r['cases']:
            for a in c['arms'].values():
                self.assertLessEqual(a['bytes'],BYTE_CAP)
                self.assertLessEqual(a['groups'],5)
                self.assertTrue(a['readback'])
                self.assertLessEqual(a['browse_calls'],2)
                self.assertNotEqual(a['status'],'RESOLVED')

    def test_exact_archive(self):
        import hashlib
        import json
        raw=(P/'result.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), 'e5a5cfe867d4f79fd7ae1019108bdce1565f639c3683734774ca9c481fb9a57b')
        self.assertEqual(run(),json.loads(raw))

    def test_scope_ambiguity_is_not_resolution(self):
        groups=[{'text':'same text','occurrences':[{'session_id':'s1','message_id':'a'},{'session_id':'s2','message_id':'b'}]}]
        result=plan(groups,2,'VERIFIED')
        self.assertEqual(result['sessions'],['s1','s2'])
        self.assertEqual(result['status'],'CANDIDATES_ONLY')

    def test_observed_replacement_loss_remains_visible(self):
        cases={c['id']:c for c in run()['cases']}
        r=cases['revision-en']['arms']
        self.assertEqual(r['semantic_direct']['hits'],1)
        self.assertEqual(r['semantic_vote2']['hits'],0)
        exact=cases['exact']['arms']
        self.assertEqual(exact['semantic_first']['hits'],0)
        self.assertEqual(exact['semantic_vote1']['hits'],2)
