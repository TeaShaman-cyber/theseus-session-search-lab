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

    def test_all_archived_prefixes_preserve_partial_accounting(self):
        import json

        rows = [json.loads(line) for line in (P / "agent-result/receipt.jsonl").read_bytes().splitlines()][1:]
        self.assertEqual(len(rows), 51)
        for n in range(len(rows) + 1):
            with self.subTest(prefix=n):
                result = summarize(rows[:n])
                self.assertEqual(result["status"], "COMPLETE" if n == 51 else "PARTIAL")
                self.assertEqual(sum(a["calls"] for a in result["arms"].values()), n)
        with self.assertRaisesRegex(ValueError, "row count"):
            summarize(rows + rows[:1])

    def test_source_labels_use_only_available_prefix(self):
        for n in range(6):
            with self.subTest(count=n):
                record = {
                    "ids": [str(i) for i in range(n)],
                    "texts": [f"source-{i}" for i in range(n)],
                    "question": "fixture",
                }
                prompt = payload(record)["messages"][1]["content"]
                expected = "\n".join(f"{letter}: source-{i}" for i, letter in enumerate("ABCEF"[:n]))
                self.assertEqual(prompt, f"Question: fixture\nSources:\n{expected or '(none)'}\nAnswer:")

    def test_exact_archived_run(self):
        import json
        import subprocess
        self.assertEqual(subprocess.check_output([sys.executable,"-B",str(P/"agent_probe.py"),"verify"]),
                         (P/"agent-result/summary.json").read_bytes())
        self.assertEqual(subprocess.check_output([sys.executable,"-B",str(P/"agent_audit.py")]),
                         (P/"agent-audit.json").read_bytes())
        d=json.loads((P/"agent-audit.json").read_bytes())
        self.assertEqual(d["duplicate_reference"],dict(recall=2,hybrid=6,hybrid_cross=3))
