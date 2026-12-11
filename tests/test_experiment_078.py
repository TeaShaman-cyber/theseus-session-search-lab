import hashlib
import pathlib
import runpy
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROBE = ROOT / "experiments/078-paired-lexical-semantic/probe.py"


class Experiment078Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probe = runpy.run_path(str(PROBE))
        cls.common = runpy.run_path(str(ROOT / "experiments/retrieval_benchmark_common.py"))

    def test_top_metrics_reports_bounded_rank_rr_and_bytes(self):
        order = ["a", "b", "c", "d"]
        sizes = {"a": 10, "b": 20, "c": 30, "d": 40}
        metric = self.common["top_metrics"](order, "c", sizes, depth=3)
        self.assertEqual(metric["rank_at_3"], 3)
        self.assertAlmostEqual(metric["reciprocal_rank_at_3"], 1 / 3)
        self.assertEqual(metric["hits"], {"top1": False, "top3": True})
        self.assertEqual(metric["returned_groups"], 3)
        self.assertEqual(metric["returned_source_bytes"], 60)

    def test_median_value_averages_even_middle_pair(self):
        self.assertEqual(self.common["median_value"]([1.0, 2.0, 3.0, 4.0]), 2.5)
        self.assertEqual(self.common["median_value"]([1.0, 2.0, 3.0]), 2.0)

    def test_bm25_order_uses_exact_sha_roster_and_operator(self):
        texts = ["alpha beta", "alpha", "gamma beta"]
        roster = {hashlib.sha256(t.encode()).hexdigest(): t for t in texts}
        order_or = self.probe["bm25_order"](roster, "alpha beta", "OR")
        order_and = self.probe["bm25_order"](roster, "alpha beta", "AND")
        both = hashlib.sha256(b"alpha beta").hexdigest()
        self.assertEqual(order_or[0], both)
        self.assertEqual(order_and, [both])

    def test_exact_roster_rejects_any_extra_searchable_text(self):
        expected = {"a" * 64, "b" * 64}
        self.probe["require_exact_roster"](expected, expected)
        with self.assertRaisesRegex(ValueError, "ROSTER_SOURCE_MISMATCH"):
            self.probe["require_exact_roster"](expected, expected | {"c" * 64})

    def test_panel_validation_rejects_score_dependent_or_duplicate_selection(self):
        base = {
            "schema": "theseus.session-search-experiment-078-panel.v1",
            "status": "FROZEN_PRE_RANKING",
            "selection": {"score_calls_before_freeze": 0},
            "selected": [
                {
                    "pair_key": "a" * 64,
                    "query_text_sha": "b" * 64,
                    "target_text_sha": "c" * 64,
                    "query_row_id": 1,
                    "target_row_id": 2,
                    "language": "RU",
                    "target_stratum": "short",
                }
            ],
        }
        self.probe["validate_panel"](base)
        bad = dict(base)
        bad["selection"] = {"score_calls_before_freeze": 1}
        with self.assertRaisesRegex(ValueError, "PANEL_SELECTED_AFTER_SCORE"):
            self.probe["validate_panel"](bad)
        dup = dict(base)
        dup["selected"] = base["selected"] * 2
        with self.assertRaisesRegex(ValueError, "PANEL_DUPLICATE_PAIR"):
            self.probe["validate_panel"](dup)


if __name__ == "__main__":
    unittest.main()
