import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/021-paraphrase-retrieval'
sys.path.insert(0,str(P))
from paraphrase_probe import data, counterpart, evaluate_arms, batches, PROFILES

class ParaphraseTest(unittest.TestCase):
    def test_frozen_queries(self):
        d=data()
        self.assertEqual(len(d['docs']),40)
        self.assertEqual(len(d['queries']),20)
        self.assertEqual(sum(bool(q['support']) for q in d['queries']),16)
        for q in d['queries']:
            self.assertEqual(counterpart(counterpart(q['id'])),q['id'])
    def test_query_roster(self):
        for name in PROFILES:
            self.assertEqual(sum(len(x['input']) for x in batches(name)),20)
    def test_symmetric_translation_fusion(self):
        d=data()
        original={q['id']:q['support']+q['contradiction'] for q in d['queries']}
        out=evaluate_arms(d,original)
        self.assertEqual(out['original']['metrics']['3']['complete'],16)
        self.assertEqual(out['translated']['metrics']['3']['complete'],16)
        self.assertEqual(out['bilingual']['metrics']['3']['complete'],16)
