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

    def test_exact_family_archive(self):
        import hashlib
        import json
        from embedding_cpu_family import replay
        root=P/'embedding-cpu-family-result'
        manifest=(root/'archive.sha256').read_bytes()
        self.assertEqual(hashlib.sha256(manifest).hexdigest(),'5b99d2569f5bc77175f68b61cfd5c228eba2636e1b5e0a7bef5a2c28adb38bde')
        for line in manifest.decode().splitlines():
            expected,name=line.split('  ',1)
            self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),expected)
        for model in PROFILES:
            self.assertEqual(replay(model,root/model),json.loads((root/model/'summary.json').read_bytes()))
