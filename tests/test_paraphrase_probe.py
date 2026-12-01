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

    def test_exact_archive(self):
        import hashlib
        import json
        from paraphrase_probe import replay, comparison, lexical
        root=P/'result'
        manifest=(root/'archive.sha256').read_bytes()
        self.assertEqual(hashlib.sha256(manifest).hexdigest(), 'f1f9c60aa4f9affe05cb31c627347edae755f6da2dcc1308cf10e781923f105b')
        for line in manifest.decode().splitlines():
            expected,name=line.split('  ',1)
            self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),expected)
        for name in PROFILES:
            self.assertEqual(replay(name,root/name),json.loads((root/name/'summary.json').read_bytes()))
        self.assertEqual(lexical(),json.loads((root/'lexical.json').read_bytes()))
        self.assertEqual(comparison(root),json.loads((root/'comparison.json').read_bytes()))
