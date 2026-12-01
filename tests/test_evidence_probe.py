import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/020-evidence-retrieval'
sys.path.insert(0,str(P))
from evidence_probe import fixture, evaluate, batches, PROFILES

class EvidenceProbeTest(unittest.TestCase):
    def test_fixture(self):
        d=fixture()
        self.assertEqual(len(d['docs']),40)
        self.assertEqual(len(d['queries']),20)
        self.assertEqual(sum(bool(x['support']) for x in d['queries']),16)
    def test_both_sides_and_hard_distractors(self):
        d=fixture()
        order={q['id']:(q['hard']+q['support']+q['contradiction'] if q['support'] else [x['id'] for x in d['docs']]) for q in d['queries']}
        for q in d['queries']:
            order[q['id']]+= [x['id'] for x in d['docs'] if x['id'] not in order[q['id']]]
        r=evaluate(d,order)
        self.assertEqual(r['3']['complete'],0)
        self.assertEqual(r['5']['complete'],16)
        self.assertEqual(r['5']['support'],16)
        self.assertEqual(r['5']['contradiction'],16)
        self.assertEqual(r['5']['hard'],48)
        self.assertEqual(r['5']['absent_hits'],20)
    def test_roster(self):
        d=fixture()
        for name in PROFILES:
            rows=list(batches(name))
            n=sum(len(x['input']) for x in rows)
            self.assertEqual(n,54 if name=='kalm-regression' else 60)
            self.assertTrue(all(x['model']==name for x in rows))
