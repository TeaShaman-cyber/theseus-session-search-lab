"""Offline regression tests for separating experiment completion and qualification."""

import copy
import json
from pathlib import Path
import unittest

from audit_receipt import classify

RECEIPT = json.loads(Path(__file__).with_name("result.json").read_text())


class ReceiptAuditTest(unittest.TestCase):
    def test_completed_comparison_does_not_qualify_both_arms(self):
        result = classify(RECEIPT)
        self.assertEqual(result["execution"], "COMPLETED")
        self.assertEqual(result["arms"]["grouped"]["qualification"], "REJECTED")
        self.assertEqual(result["arms"]["maxsim"]["qualification"], "PASS")
        self.assertEqual(result["arms"]["maxsim"]["direct_response_refusals"], 3)
        self.assertEqual(result["cleanup"], "RECORDED_RESTORED")

    def test_missing_case_is_not_success(self):
        data = copy.deepcopy(RECEIPT)
        data["arms"]["maxsim"]["checks"].pop()
        with self.assertRaisesRegex(ValueError, "CASE_ROSTER"):
            classify(data)

    def test_duplicate_case_is_not_success(self):
        data = copy.deepcopy(RECEIPT)
        rows = data["arms"]["grouped"]["checks"]
        rows[-1] = rows[0]
        with self.assertRaisesRegex(ValueError, "CASE_ROSTER"):
            classify(data)

    def test_short_result_cannot_be_pass(self):
        data = copy.deepcopy(RECEIPT)
        data["arms"]["grouped"]["checks"][-1]["status"] = "PASS"
        with self.assertRaisesRegex(ValueError, "CASE_COUNT"):
            classify(data)

    def test_score_error_must_be_finite_and_within_tolerance(self):
        for error in (float("nan"), float("inf"), -1, 0.001):
            with self.subTest(error=error):
                data = copy.deepcopy(RECEIPT)
                data["arms"]["maxsim"]["checks"][0]["max_rank_score_error"] = error
                with self.assertRaisesRegex(ValueError, "SCORE_ERROR"):
                    classify(data)

    def test_response_refusal_needs_recorded_bounded_readback(self):
        data = copy.deepcopy(RECEIPT)
        del data["arms"]["maxsim"]["checks"][-1]["bounded_readback"]
        with self.assertRaisesRegex(ValueError, "READBACK_EVIDENCE"):
            classify(data)

    def test_unconfirmed_cleanup_separate_from_algorithm_result(self):
        data = copy.deepcopy(RECEIPT)
        data["collection_inventory_restored"] = False
        result = classify(data)
        self.assertEqual(result["cleanup"], "NOT_CONFIRMED")
        self.assertEqual(result["arms"]["maxsim"]["qualification"], "PASS")
        self.assertFalse(result["lab_completion_accepted"])


if __name__ == "__main__":
    unittest.main()
