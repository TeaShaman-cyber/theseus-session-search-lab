import pathlib
import sys
import unittest

P=pathlib.Path(__file__).resolve().parents[1]/"experiments/016-multilingual-ranking"
sys.path.insert(0,str(P))
from cloud_embedding_quality import cosine, validate_vectors, score, input_roster

class CloudEmbeddingTest(unittest.TestCase):
    def test_exact_cosine(self):
        self.assertAlmostEqual(cosine([2,0],[1,1]),2**-0.5)
        self.assertEqual(cosine([1,0],[0,2]),0)
        with self.assertRaises(ValueError):
            cosine([1],[1,2])
        with self.assertRaises(ValueError):
            cosine([0,0],[1,0])

    def test_vector_admission(self):
        self.assertEqual(validate_vectors([[1,0],[0,1]],2,2),[[1,0],[0,1]])
        for bad in ([[1,0]],[[1,0],[0,0]],[[1,0],[0,float("nan")]],[[1,0],[True,1]]):
            with self.assertRaises(ValueError):
                validate_vectors(bad,2,2)

    def test_same_gold_and_budget(self):
        docs=[{"id":"a","text":"a"},{"id":"b","text":"b"},{"id":"x","text":"x"}]
        queries=[{"id":"q","text":"q","gold":["a","b"],"lang":"ru"}]
        d=dict(docs=docs,queries=queries,results=[{"query":"q","orders":{"recall":["x"]}}])
        r=score(d,[[1,0],[0.8,0.2],[-1,0],[1,0]])
        self.assertEqual(r[0]["dense"],["a","b","x"])
        self.assertEqual(set(r[0]["hybrid"]),{"a","b","x"})

    def test_source_roster(self):
        from cloud_embedding_quality import source
        d=source()
        r=input_roster(d)
        self.assertEqual(len(r),54)
        self.assertEqual(len({(x["kind"],x["id"]) for x in r}),54)

    def test_exact_cloud_archive(self):
        import hashlib
        import json
        import subprocess
        root=P/"cloud-embedding-result"
        manifest=(root/"SHA256SUMS").read_bytes()
        self.assertEqual(hashlib.sha256(manifest).hexdigest(),
                         "7065f2584c0bf2515ac4588c309a44aef8b301702a9c9b183bffe03fdacb9b9a")
        for line in manifest.decode().splitlines():
            expected,name=line.split("  ",1)
            self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),expected)
        self.assertEqual(subprocess.check_output([sys.executable,"-B",str(P/"cloud_embedding_quality.py"),"verify"]),
                         (root/"summary.json").read_bytes())
        self.assertEqual(subprocess.check_output([sys.executable,"-B",str(P/"cloud_embedding_audit.py")]),
                         (root/"audit.json").read_bytes())
        result=json.loads((root/"summary.json").read_bytes())
        self.assertEqual(result["status"],"COMPLETE")
        self.assertEqual(result["models"]["bge-m3"]["all"]["dense"]["5"]["hits"],27)
        self.assertEqual(result["models"]["qwen3-0.6b"]["all"]["dense"]["8"]["hits"],30)

    def test_confirmed_collection_retired_on_failed_validation(self):
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        from cloud_embedding_quality import qd_run, COLLECTION
        calls=[]
        def fake(path,body=None,method=None,raw_path=None):
            calls.append((path,method))
            if path=="/collections":return {"collections":[]},0
            if method=="PUT" and path.endswith(COLLECTION):return True,0
            if method=="DELETE":return True,0
            raise ValueError("synthetic failed upsert")
        with TemporaryDirectory() as d,patch("cloud_embedding_quality.qd_call",side_effect=fake):
            with self.assertRaisesRegex(ValueError,"failed upsert"):
                qd_run([dict(kind="doc",id="a",text="synthetic")],pathlib.Path(d))
        self.assertIn(("/collections/"+COLLECTION,"DELETE"),calls)
