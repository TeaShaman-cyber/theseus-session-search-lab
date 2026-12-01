import importlib.util
import pathlib
import sys
import unittest

P=pathlib.Path(__file__).resolve().parents[1]/"experiments/016-multilingual-ranking"
sys.path.insert(0,str(P))
from agent_probe import roster, outcome, payload, summarize

class AgentProbeTest(unittest.TestCase):
    def test_paired_roster_and_budget(self):
        rows=roster()
        self.assertEqual(len(rows),51)
        self.assertEqual(len({(r["query"],r["arm"]) for r in rows}),51)
        for r in rows:
            self.assertLessEqual(len(r["ids"]),5)
            p=payload(r)
            self.assertEqual(p["max_tokens"],8)
            self.assertNotIn("gold",p)
            self.assertNotIn("arm",p)

    def test_outcome_controls(self):
        r=dict(ids=["x","a","b"],gold=["a","b"])
        self.assertEqual(outcome(r,"BC"),"grounded")
        self.assertEqual(outcome(r,"CB"),"grounded")
        self.assertEqual(outcome(r,"AB"),"wrong_selection")
        self.assertEqual(outcome(r,"D"),"missed_available")
        self.assertEqual(outcome(r,"BB"),"invalid")
        self.assertEqual(outcome(r,"AZ"),"invalid")
        self.assertEqual(outcome(dict(ids=["x"],gold=["a","b"]),"D"),"deferred_incomplete")
        self.assertEqual(outcome(dict(ids=["x","y"],gold=[]),"AB"),"wrong_selection")

    def test_partial_never_complete(self):
        self.assertEqual(summarize([])["status"],"PARTIAL")

    def test_exact_archived_run(self):
        import json
        import subprocess
        self.assertEqual(subprocess.check_output([sys.executable,"-B",str(P/"agent_probe.py"),"verify"]),
                         (P/"agent-result/summary.json").read_bytes())
        self.assertEqual(subprocess.check_output([sys.executable,"-B",str(P/"agent_audit.py")]),
                         (P/"agent-audit.json").read_bytes())
        d=json.loads((P/"agent-audit.json").read_bytes())
        self.assertEqual(d["duplicate_reference"],dict(recall=2,hybrid=6,hybrid_cross=3))
