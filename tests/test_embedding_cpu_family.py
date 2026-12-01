import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/016-multilingual-ranking'
sys.path.insert(0,str(P))
from embedding_cpu_family import PROFILES, batches, admit
from cloud_embedding_quality import source

class FamilyTest(unittest.TestCase):
    def test_roster_and_recipe(self):
        d=source()
        for name,profile in PROFILES.items():
            b=list(batches(name))
            self.assertEqual(len(b),3)
            self.assertEqual(b[0]['input'],[r['text'] for r in d['docs'][:18]])
            self.assertEqual(b[1]['input'],[r['text'] for r in d['docs'][18:]])
            self.assertEqual(b[2]['input'],[profile['query_prefix']+r['text'] for r in d['queries']])
            self.assertTrue(all(x['model']==name for x in b))
    def test_admission(self):
        for name,p in PROFILES.items():
            v=[1.0]+[0.0]*(p['dim']-1)
            r={'model':name,'data':[{'index':0,'embedding':v}]}
            self.assertEqual(admit(name,r,1),[v])
            for wrong in ({'model':'wrong','data':r['data']},{'model':name,'data':[{'index':0,'embedding':v[:-1]}]},{'model':name,'data':[{'index':0,'embedding':[2.0]+v[1:]}]}):
                with self.assertRaises(ValueError):admit(name,wrong,1)
        with self.assertRaises(ValueError):list(batches('unknown'))
