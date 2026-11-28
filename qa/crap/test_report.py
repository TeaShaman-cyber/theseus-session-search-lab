import unittest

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
