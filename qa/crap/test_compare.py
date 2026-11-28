import unittest
from compare_js import compare_rows


class Comparison(unittest.TestCase):
    def test_changed_denominator_and_missing_are_explicit(self):
        def row(total, covered, score):
            return dict(path="functions/a.mjs", name="a", start_line=1, end_line=3,
                        complexity=2, coverage_kind="branch", total=total, covered=covered,
                        crap=score, population=[[2,total]] if total is not None else None)
        result = compare_rows([row(2, 1, 2.5)], [row(3, 2, 2.15)])
        self.assertEqual(result[0]["comparison"], "DENOMINATOR_CHANGED")
        self.assertIsNone(result[0]["delta"])
        result = compare_rows([row(2, 1, 2.5)], [row(2, 2, 2)])
        self.assertEqual(result[0]["delta"], -0.5)
        a, b = row(2, 1, 2.5), row(2, 2, 2)
        b["population"] = [[1,1],[2,1]]
        self.assertEqual(compare_rows([a], [b])[0]["comparison"], "POPULATION_CHANGED")
        self.assertIsNone(compare_rows([a], [b])[0]["delta"])
        self.assertEqual(compare_rows([row(2, 1, 2.5)], [row(None, None, None)])[0]["comparison"], "UNKNOWN")
