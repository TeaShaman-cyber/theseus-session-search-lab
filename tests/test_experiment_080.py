from __future__ import annotations

import runpy
import sqlite3
import tempfile
import textwrap
import unittest
from pathlib import Path

from experiments.retrieval_benchmark_common import _sha
from session_search.search import fts_query


ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "experiments/080-self-match-free-correction/probe.py"


class SelfMatchExclusionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probe = runpy.run_path(str(PROBE))

    @staticmethod
    def sha(number: int) -> str:
        return f"{number:064x}"

    def test_score_lexical_arms_runs_strict_and_recall_through_shared_wrapper(self):
        calls = []

        def timed(call):
            return call(), 1.25

        def lexical_order(corpus, query, *, recall):
            calls.append((corpus, query, recall))
            return [self.sha(1), self.sha(2)]

        donor = {
            "_timed": timed,
            "_lexical_order": lexical_order,
            "_arm": lambda order, target, sizes, elapsed: {
                "order": order,
                "target": target,
                "latency_ms": elapsed,
            },
        }
        scored = self.probe["_score_lexical_arms"](
            donor, "frozen-corpus", "frozen-query", self.sha(2), {self.sha(1): 4, self.sha(2): 5}
        )

        self.assertEqual(
            calls,
            [
                ("frozen-corpus", "frozen-query", False),
                ("frozen-corpus", "frozen-query", True),
            ],
        )
        self.assertEqual(set(scored), {"lexical_strict", "lexical_recall"})
        self.assertEqual(scored["lexical_strict"]["order"], [self.sha(1), self.sha(2)])
        self.assertEqual(scored["lexical_recall"]["latency_ms"], 1.25)

    def test_case_record_preserves_frozen_panel_metadata_without_raw_text(self):
        panel_row = {
            "pair_key": "private-pair-key",
            "language": "RU",
            "target_stratum": "long",
            "query_text_sha": self.sha(1),
            "ignored_private_field": "must-not-copy",
        }
        scored = {"bm25_or": {"rank_at_10": 2}}
        record = self.probe["_case_record"](panel_row, self.sha(2), scored)

        self.assertEqual(
            record,
            {
                "pair_key": "private-pair-key",
                "language": "RU",
                "target_stratum": "long",
                "query_text_sha": self.sha(1),
                "target_text_sha": self.sha(2),
                "arms": scored,
            },
        )

    def test_078_semantic_search_fetches_eleven_then_excludes_query_before_top_ten(self):
        query = "frozen semantic query"
        target = "frozen semantic target"
        query_sha = _sha(query)
        target_sha = _sha(target)
        order = [query_sha, target_sha, *[self.sha(i) for i in range(2, 11)]]

        donor_source = textwrap.dedent(
            """
            from experiments.retrieval_benchmark_common import _arm
            DEPTH = 10

            class FakeIndex:
                def search(self, vector, expected, generation, *, limit):
                    observed["limit"] = limit
                    return {
                        "candidates": [{"text_sha": key} for key in order[:limit]]
                    }

            observed = {}
            order = []
            index = FakeIndex()

            def _load_case_texts(corpus, row):
                return row["query"], row["target"]

            def _lexical_order(corpus, query, *, recall, depth=10):
                return []

            def run(row):
                query, _target = _load_case_texts(None, row)
                semantic = index.search([1.0], ["roster"], "a" * 64, limit=DEPTH)
                ranked = [candidate["text_sha"] for candidate in semantic["candidates"]]
                return _arm(ranked, row["target_text_sha"], row["sizes"], 1.0)
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            donor_path = Path(directory) / "donor.py"
            donor_path.write_text(donor_source, encoding="utf-8")
            donor = self.probe["_instrument_donor"](
                donor_path, ("semantic_maxsim",)
            )
            donor["order"] = order
            result = donor["run"]({
                "query": query,
                "target": target,
                "query_text_sha": query_sha,
                "target_text_sha": target_sha,
                "sizes": {key: 1 for key in order},
            })

        self.assertEqual(donor["observed"]["limit"], 11)
        self.assertEqual(result["rank_at_10"], 1)
        self.assertTrue(result["query_text_excluded"])
        self.assertEqual(result["query_exclusion_stage"], "after_prefetch")
        self.assertEqual(result["candidate_count_before_exclusion"], 11)
        self.assertEqual(result["candidate_count_after_exclusion"], 10)

    def test_079_semantic_query_after_membership_fetches_eleven_then_excludes_query(self):
        query = "frozen source query"
        target = "frozen target reply"
        query_sha = _sha(query)
        target_sha = _sha(target)
        order = [query_sha, target_sha, *[self.sha(i) for i in range(2, 11)]]
        donor_source = textwrap.dedent(
            """
            from experiments.retrieval_benchmark_common import _arm
            DEPTH = 10
            observed = {}
            order = []

            def _load_case_texts(corpus, row):
                return row["query"], row["target"]

            def semantic_query_after_membership(index, vector, expected, generation, *, limit=DEPTH):
                observed["limit"] = limit
                return {
                    "candidates": [{"text_sha": key} for key in order[:limit]]
                }

            def _lexical_order(corpus, query, *, recall, depth=10):
                return []

            def run(row):
                query, _target = _load_case_texts(None, row)
                semantic = semantic_query_after_membership(
                    None, [1.0], ["roster"], "a" * 64, limit=DEPTH
                )
                ranked = [candidate["text_sha"] for candidate in semantic["candidates"]]
                return _arm(ranked, row["target_text_sha"], row["sizes"], 1.0)
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            donor_path = Path(directory) / "donor.py"
            donor_path.write_text(donor_source, encoding="utf-8")
            donor = self.probe["_instrument_donor"](
                donor_path, ("semantic_maxsim",)
            )
            donor["order"] = order
            result = donor["run"]({
                "query": query,
                "target": target,
                "query_text_sha": query_sha,
                "target_text_sha": target_sha,
                "sizes": {key: 1 for key in order},
            })

        self.assertEqual(donor["observed"]["limit"], 11)
        self.assertEqual(result["rank_at_10"], 1)
        self.assertTrue(result["query_text_excluded"])
        self.assertEqual(result["query_exclusion_stage"], "after_prefetch")
        self.assertEqual(result["candidate_count_before_exclusion"], 11)
        self.assertEqual(result["candidate_count_after_exclusion"], 10)

    def test_removes_query_text_and_refills_the_evaluated_depth(self):
        order = [self.sha(1), *[self.sha(i) for i in range(2, 13)]]
        corrected, removed = self.probe["_exclude_query_text"](order, self.sha(1), 10)
        self.assertTrue(removed)
        self.assertEqual(corrected, [self.sha(i) for i in range(2, 12)])
        self.assertEqual(len(corrected), 10)
        self.assertNotIn(self.sha(1), corrected)

    def test_keeps_the_first_ten_when_query_text_is_absent(self):
        order = [self.sha(i) for i in range(1, 13)]
        corrected, removed = self.probe["_exclude_query_text"](order, self.sha(99), 10)
        self.assertFalse(removed)
        self.assertEqual(corrected, order[:10])

    def test_query_text_at_the_extra_candidate_boundary_does_not_shorten_depth(self):
        order = [*[self.sha(i) for i in range(1, 11)], self.sha(99)]
        corrected, removed = self.probe["_exclude_query_text"](order, self.sha(99), 10)
        self.assertTrue(removed)
        self.assertEqual(corrected, order[:10])

    def test_rejects_duplicate_candidate_text_hashes(self):
        order = [self.sha(1), self.sha(2), self.sha(2)]
        with self.assertRaisesRegex(ValueError, "CANDIDATE_DUPLICATE_TEXT"):
            self.probe["_exclude_query_text"](order, self.sha(1), 2)

    def test_rejects_malformed_query_hash(self):
        with self.assertRaisesRegex(ValueError, "QUERY_TEXT_SHA"):
            self.probe["_exclude_query_text"]([self.sha(1)], "not-a-sha", 1)

    def test_rejects_malformed_candidate_hash(self):
        with self.assertRaisesRegex(ValueError, "CANDIDATE_TEXT_SHA"):
            self.probe["_exclude_query_text"]([self.sha(1), "bad"], self.sha(1), 1)

    def test_rejects_invalid_depth(self):
        with self.assertRaisesRegex(ValueError, "DEPTH_INVALID"):
            self.probe["_exclude_query_text"]([self.sha(1)], self.sha(1), 0)

    def test_donor_wrapper_excludes_query_before_top_ten_metrics(self):
        query = "the frozen source query"
        target = "the frozen target reply"
        query_sha = _sha(query)
        target_sha = _sha(target)
        order = [query_sha, target_sha, *[self.sha(i) for i in range(2, 11)]]
        donor_source = textwrap.dedent(
            '''
            from experiments.retrieval_benchmark_common import _arm

            def _load_case_texts(corpus, row):
                return row["query"], row["target"]

            def _lexical_order(corpus, query, *, recall, depth=10):
                return []

            def run(row):
                _load_case_texts(None, row)
                return _arm(row["order"], row["target_text_sha"], row["sizes"], 1.0)
            '''
        )
        with tempfile.TemporaryDirectory() as directory:
            donor_path = Path(directory) / "donor.py"
            donor_path.write_text(donor_source, encoding="utf-8")
            donor = self.probe["_instrument_donor"](
                donor_path, ("bm25_or", "lexical_strict")
            )
            result = donor["run"]({
                "query": query,
                "target": target,
                "query_text_sha": query_sha,
                "target_text_sha": target_sha,
                "order": order,
                "sizes": {key: 1 for key in order},
            })

        self.assertEqual(result["rank_at_10"], 1)
        self.assertTrue(result["query_text_excluded"])
        self.assertEqual(result["candidate_count_before_exclusion"], 11)
        self.assertEqual(result["candidate_count_after_exclusion"], 10)
        self.assertEqual(donor["DEPTH"], 11)

    def test_bm25_query_removal_before_ranking_matches_a_fresh_excluded_roster(self):
        documents = [
            "alpha beta alpha beta",
            "alpha alpha alpha",
            "beta beta beta",
            "alpha beta",
            "alpha gamma",
            "beta gamma",
        ]
        query_text = documents[0]
        query_sha = _sha(query_text)
        rows = [(self.sha(index + 1), text) for index, text in enumerate(documents)]
        query_key = rows[0][0]
        query_rowid = 1

        def build(selected):
            db = sqlite3.connect(":memory:")
            db.execute("CREATE VIRTUAL TABLE docs USING fts5(body)")
            db.executemany(
                "INSERT INTO docs(rowid,body) VALUES(?,?)",
                [(index + 1, text) for index, (_key, text) in enumerate(selected)],
            )
            return db

        def ranked_keys(db, rowid_map):
            result = db.execute(
                "SELECT rowid FROM docs WHERE docs MATCH ? ORDER BY bm25(docs),rowid",
                (fts_query("alpha beta", operator="OR"),),
            ).fetchall()
            return [rowid_map[rowid] for (rowid,) in result]

        original = build(rows)
        original_map = {index + 1: key for index, (key, _text) in enumerate(rows)}
        original_order = ranked_keys(original, original_map)

        original.execute("DELETE FROM docs WHERE rowid=?", (query_rowid,))
        filtered_map = {
            rowid: key for rowid, (key, _text) in enumerate(rows, start=1)
            if key != query_key
        }
        deleted_order = ranked_keys(original, filtered_map)
        original.execute(
            "INSERT INTO docs(rowid,body) VALUES(?,?)",
            (query_rowid, documents[0]),
        )

        filtered_rows = rows[1:]
        fresh = build(filtered_rows)
        fresh_map = {index + 1: key for index, (key, _text) in enumerate(filtered_rows)}
        fresh_order = ranked_keys(fresh, fresh_map)

        self.assertEqual(deleted_order, fresh_order)
        self.assertEqual(ranked_keys(original, original_map), original_order)
        self.assertNotIn(query_sha, [_sha(text) for text in documents[1:]])
        original.close()
        fresh.close()

    def test_donor_wrapper_records_pre_ranking_exclusion(self):
        query = "the frozen source query"
        target = "the frozen target reply"
        query_sha = _sha(query)
        target_sha = _sha(target)
        order = [target_sha, *[self.sha(i) for i in range(2, 12)]]
        donor_source = textwrap.dedent(
            """
            from experiments.retrieval_benchmark_common import _arm

            def _load_case_texts(corpus, row):
                return row["query"], row["target"]

            def _lexical_order(corpus, query, *, recall, depth=10):
                return []

            def run(row):
                _load_case_texts(None, row)
                _set_exclusion_before_rank(True)
                try:
                    return _arm(row["order"], row["target_text_sha"], row["sizes"], 1.0)
                finally:
                    _set_exclusion_before_rank(False)
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            donor_path = Path(directory) / "donor.py"
            donor_path.write_text(donor_source, encoding="utf-8")
            donor = self.probe["_instrument_donor"](donor_path, ("bm25_or",))
            result = donor["run"]({
                "query": query,
                "target": target,
                "query_text_sha": query_sha,
                "target_text_sha": target_sha,
                "order": order,
                "sizes": {key: 1 for key in order},
            })

        self.assertEqual(result["rank_at_10"], 1)
        self.assertTrue(result["query_text_excluded"])
        self.assertFalse(result["query_text_present_in_prefetch"])
        self.assertFalse(result["query_text_removed_from_prefetch"])
        self.assertEqual(result["query_exclusion_stage"], "before_ranking")

    def test_instrumented_078_bm25_excludes_query_from_roster_before_ranking(self):
        query = "the frozen source query"
        target = "the frozen target reply"
        query_sha = _sha(query)
        target_sha = _sha(target)
        candidate_hashes = [self.sha(i) for i in range(2, 13)]
        donor_source = textwrap.dedent(
            """
            from experiments.retrieval_benchmark_common import _arm
            observed = {}

            def _load_case_texts(corpus, row):
                return row["query"], row["target"]

            def bm25_order(roster, query, operator):
                observed["keys"] = set(roster)
                return sorted(roster)

            def _lexical_order(corpus, query, *, recall, depth=10):
                return []

            def run(row):
                query, _target = _load_case_texts(None, row)
                order = bm25_order(row["roster"], query, "OR")
                return _arm(order, row["target_text_sha"], row["sizes"], 1.0)
            """
        )
        roster = {query_sha: query, **{key: "candidate" for key in candidate_hashes}}
        with tempfile.TemporaryDirectory() as directory:
            donor_path = Path(directory) / "donor.py"
            donor_path.write_text(donor_source, encoding="utf-8")
            donor = self.probe["_instrument_donor"](donor_path, ("bm25_or",))
            result = donor["run"]({
                "query": query,
                "target": target,
                "query_text_sha": query_sha,
                "target_text_sha": target_sha,
                "roster": roster,
                "sizes": {key: 9 for key in roster},
            })

        self.assertNotIn(query_sha, donor["observed"]["keys"])
        self.assertTrue(result["query_text_excluded"])
        self.assertEqual(result["query_exclusion_stage"], "before_ranking")
        self.assertFalse(result["query_text_present_in_prefetch"])
        self.assertEqual(result["candidate_count_after_exclusion"], 10)

    def test_instrumented_079_bm25_excludes_query_row_during_ranking_and_restores_it(self):
        query = "alpha beta alpha beta"
        target = "alpha beta"
        query_sha = _sha(query)
        target_sha = _sha(target)
        rows = sorted([
            (query_sha, query),
            (target_sha, target),
            (self.sha(3), "alpha alpha alpha"),
            (self.sha(4), "beta beta beta"),
            (self.sha(5), "alpha gamma"),
            (self.sha(6), "beta gamma"),
        ])
        db = sqlite3.connect(":memory:")
        db.execute("CREATE VIRTUAL TABLE docs USING fts5(body)")
        db.executemany(
            "INSERT INTO docs(rowid,body) VALUES(?,?)",
            [(index + 1, text) for index, (_key, text) in enumerate(rows)],
        )
        rowid_by_sha = {key: index + 1 for index, (key, _text) in enumerate(rows)}
        donor_source = textwrap.dedent(
            """
            from experiments.retrieval_benchmark_common import _arm
            DEPTH = 10
            observed = {}

            def _load_case_texts(corpus, row):
                return row["query"], row["target"]

            def _bm25_order(db, ordered, query):
                observed["query_row_present_during_rank"] = db.execute(
                    "SELECT 1 FROM docs WHERE rowid=?", (observed["query_rowid"],)
                ).fetchone() is not None
                matches = db.execute(
                    "SELECT rowid FROM docs WHERE docs MATCH ? ORDER BY bm25(docs),rowid LIMIT ?",
                    ("alpha OR beta", DEPTH),
                ).fetchall()
                return [ordered[rowid - 1][0] for (rowid,) in matches]

            def _lexical_order(corpus, query, *, recall, depth=10):
                return []

            def run(row):
                query, _target = _load_case_texts(None, row)
                observed["query_rowid"] = row["query_rowid"]
                order = _bm25_order(row["db"], row["ordered"], query)
                return _arm(order, row["target_text_sha"], row["sizes"], 1.0)
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            donor_path = Path(directory) / "donor.py"
            donor_path.write_text(donor_source, encoding="utf-8")
            donor = self.probe["_instrument_donor"](donor_path, ("bm25_or",))
            result = donor["run"]({
                "query": query,
                "target": target,
                "query_text_sha": query_sha,
                "target_text_sha": target_sha,
                "query_rowid": rowid_by_sha[query_sha],
                "db": db,
                "ordered": rows,
                "sizes": {key: len(text) for key, text in rows},
            })

        self.assertFalse(donor["observed"]["query_row_present_during_rank"])
        self.assertTrue(result["query_text_excluded"])
        self.assertEqual(result["query_exclusion_stage"], "before_ranking")
        self.assertFalse(result["query_text_present_in_prefetch"])
        self.assertIsNotNone(db.execute(
            "SELECT 1 FROM docs WHERE rowid=?", (rowid_by_sha[query_sha],)
        ).fetchone())
        self.assertEqual(db.execute("SELECT count(*) FROM docs").fetchone()[0], len(rows))
        db.close()

    def test_summary_reports_exclusion_for_every_expected_arm(self):
        arms = ("bm25_or", "lexical_strict")
        private = {
            "cases": [
                {
                    "arms": {
                        "bm25_or": {
                            "query_text_excluded": True,
                            "query_text_present_in_prefetch": False,
                            "query_text_removed_from_prefetch": False,
                            "query_exclusion_stage": "before_ranking",
                            "candidate_count_after_exclusion": 10,
                        },
                        "lexical_strict": {
                            "query_text_excluded": True,
                            "query_text_present_in_prefetch": True,
                            "query_text_removed_from_prefetch": True,
                            "query_exclusion_stage": "after_prefetch",
                            "candidate_count_after_exclusion": 4,
                        },
                    }
                }
            ]
        }
        summary = self.probe["_summarize_exclusion"]({}, private, arms)
        self.assertEqual(
            summary["query_self_match_exclusion"]["arms"]["bm25_or"][
                "query_text_exclusion_applied"
            ],
            1,
        )
        self.assertEqual(
            summary["query_self_match_exclusion"]["arms"]["bm25_or"][
                "exclusion_stage_counts"
            ],
            {"before_ranking": 1},
        )
        self.assertEqual(
            summary["query_self_match_exclusion"]["arms"]["lexical_strict"][
                "post_exclusion_candidate_counts"
            ],
            {"4": 1},
        )
        self.assertFalse(summary["query_self_match_exclusion"]["query_text_in_any_evaluated_top10"])

    def test_summary_rejects_missing_arm(self):
        with self.assertRaisesRegex(ValueError, "ARM_SET_MISMATCH"):
            self.probe["_summarize_exclusion"](
                {},
                {"cases": [{"arms": {"bm25_or": {
                    "query_text_excluded": True,
                    "query_text_present_in_prefetch": False,
                    "query_text_removed_from_prefetch": False,
                    "query_exclusion_stage": "before_ranking",
                    "candidate_count_after_exclusion": 10,
                }}}]},
                ("bm25_or", "lexical_strict"),
            )

    def test_summary_rejects_over_depth_result(self):
        with self.assertRaisesRegex(ValueError, "POST_EXCLUSION_DEPTH"):
            self.probe["_summarize_exclusion"](
                {},
                {"cases": [{"arms": {
                    "bm25_or": {
                        "query_text_excluded": True,
                        "query_text_present_in_prefetch": False,
                        "query_text_removed_from_prefetch": False,
                        "query_exclusion_stage": "before_ranking",
                        "candidate_count_after_exclusion": 11,
                    },
                    "lexical_strict": {
                        "query_text_excluded": True,
                        "query_text_present_in_prefetch": False,
                        "query_text_removed_from_prefetch": False,
                        "query_exclusion_stage": "after_prefetch",
                        "candidate_count_after_exclusion": 1,
                    },
                }}]},
                ("bm25_or", "lexical_strict"),
            )


if __name__ == "__main__":
    unittest.main()
