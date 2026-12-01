import math
import pathlib
import sys
import unittest

P = pathlib.Path(__file__).resolve().parents[1] / 'experiments/016-multilingual-ranking'
sys.path.insert(0, str(P))
from nemotron_cpu import batches, admit, DIM
from cloud_embedding_quality import source

class CpuEmbeddingTests(unittest.TestCase):
    def test_exact_input_roster(self):
        d = source()
        rows = list(batches())
        self.assertEqual(len(rows), 3)
        self.assertEqual([x['input'] for x in rows], [
            ['passage: '+x['text'] for x in d['docs'][:18]],
            ['passage: '+x['text'] for x in d['docs'][18:]],
            ['query: '+x['text'] for x in d['queries']]])

    def test_response_index_and_normalization(self):
        v = [1.0] + [0.0]*(DIM-1)
        w = [0.0, 1.0] + [0.0]*(DIM-2)
        self.assertEqual(admit({'model':'nemotron-q8','data':[{'index':1,'embedding':w},{'index':0,'embedding':v}]},2), [v,w])
        for data in ([{'index':0,'embedding':v},{'index':0,'embedding':w}],
                     [{'index':0,'embedding':v[:-1]},{'index':1,'embedding':w}],
                     [{'index':0,'embedding':[2.0]+v[1:]},{'index':1,'embedding':w}],
                     [{'index':0,'embedding':[math.nan]+v[1:]},{'index':1,'embedding':w}]):
            with self.assertRaises(ValueError):
                admit({'model':'nemotron-q8','data':data},2)
        with self.assertRaises(ValueError):
            admit({'model':'wrong','data':[{'index':0,'embedding':v}]},1)
