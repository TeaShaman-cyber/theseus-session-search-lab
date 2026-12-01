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
