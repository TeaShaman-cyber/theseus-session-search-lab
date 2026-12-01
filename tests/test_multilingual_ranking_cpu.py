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

    def test_archived_cpu_replay(self):
        import json
        import subprocess
        self.assertEqual(subprocess.check_output([sys.executable,"-B",str(P/"ranking_probe.py"),"verify"]),
                         (P/"summary-v2.json").read_bytes())
        self.assertEqual(subprocess.check_output([sys.executable,"-B",str(P/"independent.py")]),
                         (P/"audit.json").read_bytes())
        data=json.loads((P/"audit.json").read_bytes())
        self.assertEqual(data["counts"]["hybrid_cross"]["5"]["hits"],21)
        self.assertEqual(data["counts"]["recall"]["5"]["hits"],10)
        self.assertEqual(len(data["controls"]["absent"]["hybrid_cross"]),8)

    def test_engineering_aggregate_and_failed_baseline(self):
        import json
        from ranking_probe import summarize
        data=json.loads((P/"result/receipt.json").read_bytes())
        result=summarize(data)
        self.assertEqual(result["all"]["recall"]["5"]["required"],32)
        self.assertEqual(result["all"]["recall"]["5"]["queries"],16)
        data["baseline003"]["overall"]="FAIL"
        with self.assertRaises(ValueError):
            summarize(data)

    def test_incomplete_dense_score_roster_rejected(self):
        import json
        from ranking_probe import summarize
        data=json.loads((P/"result/receipt.json").read_bytes())
        row=data["results"][0]
        missing=next(k for k in row["scores"]["dense"] if k not in row["orders"]["dense"])
        row["scores"]["dense"].pop(missing)
        with self.assertRaises(ValueError):
            summarize(data)
