"""Single-use pilot feedback is not comparative retrieval evidence."""

import unittest
from session_search.retrieval_experience import (
    FEEDBACK_REQUEST_SCHEMA,
    FEEDBACK_RECORD_SCHEMA,
    feedback_ref_for_request,
    feedback_record_to_episode,
    validate_feedback_request,
    aggregate_patterns,
)
from session_search.semantic_pilot_feedback import audit_completion


def request(ref="c" * 32, *, usefulness="useful", failure="none"):
    return {
        "schema": FEEDBACK_REQUEST_SCHEMA,
        "baseline_request_ref": ref,
        "result_request_ref": None,
        "failure_class": failure,
        "operator": {"name": "semantic_pilot_assessment", "version": "v1"},
        "outcome": "unknown",
        "notes": "usefulness: " + usefulness,
    }


def record(req):
    return {
        "schema": FEEDBACK_RECORD_SCHEMA,
        "feedback_ref": feedback_ref_for_request(req),
        "received_at": "2026-12-04T00:00:00Z",
        "feedback": req,
    }


class PilotFeedbackTest(unittest.TestCase):
    def test_single_use_not_comparative(self):
        item = record(request())
        self.assertEqual(item["feedback_ref"], "d16160cd4fb96e2f95cad3727b9009fc")
        episode = feedback_record_to_episode(item)
        self.assertFalse(episode["aggregation_eligible"])
        self.assertEqual(episode["baseline"]["status"], "SINGLE_USE_ASSESSMENT")
        group = next(iter(aggregate_patterns([episode])["patterns"].values()))
        self.assertEqual((group["eligible"], group["ineligible"]), (0, 1))

    def test_refuse_arbitrary_notes_or_comparison(self):
        for change in (
            {"notes": "private text"},
            {"notes": None},
            {"outcome": "improved"},
            {"result_request_ref": "d" * 32},
            {"failure_class": "arbitrary"},
            {"operator": {"name": "semantic_pilot_assessment", "version": "v2"}},
        ):
            with self.assertRaisesRegex(ValueError, "SEMANTIC_ASSESSMENT_INVALID"):
                validate_feedback_request({**request(), **change})

    def test_completion_counts_distinct_eligible_requests(self):
        a, b, c, d = ("a" * 32, "b" * 32, "c" * 32, "d" * 32)
        first = record(request(a))
        second = record(request(b, usefulness="unknown", failure="unknown"))
        conflict = record(request(a, usefulness="unhelpful", failure="low_relevance"))
        outside = record(request(d))
        result = audit_completion([a, b, c], [first, first, second, conflict, outside])
        self.assertEqual(result["eligible"], 3)
        self.assertEqual(result["assessed"], 2)
        self.assertEqual(result["unambiguous"], 1)
        self.assertEqual(result["missing"], 1)
        self.assertEqual(result["conflicting"], 1)
        self.assertEqual(result["outside_roster"], 1)
        self.assertEqual(result["duplicate_records"], 1)
        self.assertEqual(
            result["usefulness"], {"useful": 0, "unhelpful": 0, "unknown": 1}
        )
        self.assertEqual(result["completion_ratio"], 2 / 3)
        self.assertNotIn(a, str(result))

    def test_empty_and_duplicate_denominator(self):
        self.assertIsNone(audit_completion([], [])["completion_ratio"])
        with self.assertRaises(ValueError):
            audit_completion(["a" * 32, "a" * 32], [])

    def test_legacy_record_does_not_count(self):
        req = request()
        req["operator"] = {"name": "legacy", "version": "v1"}
        result = audit_completion(["c" * 32], [record(req)])
        self.assertEqual(result["assessed"], 0)
        self.assertEqual(result["ignored_comparative_records"], 1)
