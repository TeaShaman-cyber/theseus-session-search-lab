import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/025-preserving-context'
sys.path.insert(0,str(P))
from preserving_probe import extend, ids, run, wire, CAP

def group(text,sid,mid):
    return dict(text=text,occurrences=[dict(session_id=sid,message_id=mid)])

class PreservingTest(unittest.TestCase):
    def test_seed_occurrences_are_monotonic(self):
        seeds=[group('one','s','a'),group('two','s','b')]
        more=[group('one','other','c')]+[group(str(i),'s',str(i)) for i in range(10)]
        out=extend(seeds,more)
        self.assertTrue(ids(seeds)<=ids(out))
        self.assertIn(('other','c'),ids(out))
        self.assertLessEqual(len(out),5)
        self.assertLessEqual(len(wire(out)),CAP)
    def test_budget_does_not_evict_seed(self):
        seeds=[group('a'*3900,'s','a')]
        self.assertEqual(extend(seeds,[group('b'*3900,'s','b')]),seeds)
    def test_oversized_seed_refused(self):
        with self.assertRaises(ValueError):extend([group('a'*5000,'s','a')],[])
    def test_archive_invariants(self):
        r=run()
        self.assertEqual(r['messages'],252)
        self.assertEqual(len(r['cases']),14)
        for c in r['cases']:
            for name,a in c['arms'].items():
                self.assertLessEqual(a['bytes'],CAP)
                self.assertLessEqual(a['groups'],5)
                self.assertLessEqual(a['calls'],3)
                if name.startswith('preserve'):self.assertEqual(a['seed_loss'],0)

    def test_exact_archive(self):
        import hashlib
        import json
        raw=(P/'result.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), '60471ce3b25b09a1dc7fd738a432f1a9e4fa062bf024904dccc8df14b30d8729')
        self.assertEqual(run(),json.loads(raw))

    def test_full_packet_preserves_admitted_occurrences(self):
        seed=[group(str(i),'s',str(i)) for i in range(5)]
        self.assertEqual(extend(seed,[group('new','s','6')]),seed)
