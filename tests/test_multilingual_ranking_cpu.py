import importlib.util
import pathlib
import sys
import unittest

P = pathlib.Path(__file__).resolve().parents[1]/"experiments/016-multilingual-ranking"
sys.path.insert(0,str(P))
from ranking_probe import fusion, metrics, rank

class RankingTest(unittest.TestCase):
    def test_exact_roster_and_ties(self):
        self.assertEqual(rank(["b","a"],[1,1]),["a","b"])
        with self.assertRaises(ValueError):
            rank(["a","a"],[1,2])
        with self.assertRaises(ValueError):
            rank(["a"],[float("nan")])

    def test_fusion_and_budget(self):
        self.assertEqual(fusion(["b","a"],["a","c"],2),["a","b"])
        self.assertEqual(fusion([],["c"],3),["c"])

    def test_partial_coverage_and_no_signal(self):
        self.assertEqual(metrics(["a","noise"],["a","b"],2),
                         dict(hits=1,required=2,complete=False,noise=1,first_rank=1,returned=2))
        self.assertEqual(metrics(["noise"],[],2),
                         dict(hits=0,required=0,complete=False,noise=1,first_rank=None,returned=1))
