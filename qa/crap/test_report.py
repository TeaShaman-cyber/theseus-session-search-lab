import unittest
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from crapper.coverage import FileCoverage
from crapper.languages import functions_in_file
from report import score_function


class Calibration(unittest.TestCase):
    def test_known_branch_and_unknown(self):
        source = "def choose(x):\n    if x:\n        return 1\n    return 0\n"
        f, = functions_in_file("python", source, "session_search/cal.py", ".")
        self.assertEqual(f.complexity, 2)
        self.assertIsNone(score_function(f, None)["crap"])
        record = FileCoverage()
        self.assertIsNone(score_function(f, record)["crap"])
        record.branches[2] = (1, 2)
        row = score_function(f, record)
        self.assertEqual((row["coverage_kind"], row["covered"], row["total"], row["crap"]), ("branch", 1, 2, 2.5))
        record.branches[2] = (0, 2)
        self.assertEqual(score_function(f, record)["crap"], 6)
        record.branches[2] = (2, 2)
        self.assertEqual(score_function(f, record)["crap"], 2)

    def test_report_includes_tracked_operational_scripts(self):
        report = Path(__file__).with_name("report.py").resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            for name in ("session_search/core.py", "scripts/operational.py", "scripts/unprofiled.py", "tests/excluded.py"):
                path = root / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("def choose(x):\n    if x:\n        return 1\n    return 0\n")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.name=QA", "-c", "user.email=qa@example.invalid",
                            "commit", "-qm", "fixture"], cwd=root, check=True)
            (root / "python.lcov").write_text(
                "SF:scripts/operational.py\nBRDA:2,0,0,1\nBRDA:2,0,1,0\nend_of_record\n")
            (root / "js.lcov").write_text("")
            subprocess.run([sys.executable, str(report), "--python-lcov", "python.lcov",
                            "--js-lcov", "js.lcov", "--out", "output"],
                           cwd=root, check=True, capture_output=True)
            result = json.loads((root / "output/crap.json").read_text())
            rows = {r["path"]: r for r in result["rows"]}
            self.assertEqual(set(rows), {"session_search/core.py", "scripts/operational.py", "scripts/unprofiled.py"})
            self.assertEqual(rows["scripts/operational.py"]["crap"], 2.5)
            self.assertIsNone(rows["scripts/unprofiled.py"]["crap"])
            self.assertEqual(result["summary"]["python"]["units"], 3)
            self.assertIn("scripts/operational.py", (root / "output/crap.md").read_text())

    def test_nested_js_policy_and_line_fallback(self):
        source = "function outer(x) {\n  function inner(y) { if (y) return 1; return 0; }\n  return inner(x);\n}\n"
        f, = functions_in_file("typescript", source, "functions/cal.mjs", ".")
        self.assertEqual((f.name, f.complexity), ("outer", 2))
        record = FileCoverage()
        record[2] = (1, 1)
        record[3] = (0, 1)
        row = score_function(f, record)
        self.assertEqual((row["coverage_kind"], row["crap"]), ("line", 2.5))


if __name__ == "__main__":
    unittest.main()
