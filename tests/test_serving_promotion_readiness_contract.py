"""Finite models for promotion evidence and provider-currentness receipts."""
import copy
import itertools
import unittest

from session_search import serving_promotion_readiness as readiness
from test_serving_promotion_readiness import manifest, replacement, repo_state, qa_state


def evaluate(raw, repo=None, qa=None):
    return readiness.evaluate_serving_promotion_readiness(
        raw, repo_state=repo_state() if repo is None else repo,
        qa_state=qa_state() if qa is None else qa,
    )


class PromotionReadinessContract(unittest.TestCase):
    def test_provider_binding_matrix(self):
        # The second shard's upper bound is 2500. Equal bounds are sufficient.
        # Neither an absent binding nor a conflicting one proves currentness.
        modes = {
            "none": "UNKNOWN_WITHOUT_SOURCE_WATERMARK",
            "watermark": "BOUND_PROVIDER_WATERMARK",
            "snapshot": "BOUND_PROVIDER_SNAPSHOT",
            "both": "UNKNOWN_WITHOUT_SOURCE_WATERMARK",
        }
        checked = 0
        for binding, observed, accepted, consistent, known_bounds in itertools.product(
            modes, [2499, 2500, 2501, None], ["a" * 64, "8" * 64],
            [True, False], [True, False],
        ):
            raw = manifest()
            raw["replacement_shards"] = [
                replacement("gemini-0001", "one", None),
                replacement("gemini-0002", "two", "d" * 64),
            ]
            for shard in raw["replacement_shards"]:
                shard["provider"] = "gemini"
                if not known_bounds:
                    shard["time_max"] = None
            if not consistent:
                raw["replacement_shards"][1]["accepted_set_sha256"] = "8" * 64
            raw["source_watermarks"] = []
            raw["source_snapshots"] = []
            if binding in ("watermark", "both"):
                raw["source_watermarks"] = [{
                    "provider": "gemini", "observed_through": observed,
                    "status": "PROVIDER_REPORTED_NO_KNOWN_GAPS",
                    "basis": "provider_export_manifest", "accepted_set_sha256": accepted,
                }]
            if binding in ("snapshot", "both"):
                raw["source_snapshots"] = [{
                    "provider": "gemini", "source_scope": "GEMINI_APPS_ACTIVITY",
                    "observed_through": observed, "basis": "provider_takeout_request_receipt",
                    "accepted_set_sha256": accepted,
                }]
            expected = []
            if observed is None:
                if binding in ("watermark", "both"):
                    expected.append("SOURCE_WATERMARK_TIME_INVALID:gemini")
                if binding in ("snapshot", "both"):
                    expected.append("SOURCE_SNAPSHOT_TIME_INVALID:gemini")
            if not known_bounds:
                expected += ["TIME_BOUNDS_INVALID:gemini-0001", "TIME_BOUNDS_INVALID:gemini-0002"]
            if not consistent:
                expected.append("ACCEPTED_SET_INCONSISTENT:gemini")
            if binding == "both":
                expected.append("SOURCE_CURRENTNESS_BINDING_CONFLICT:gemini")
            elif binding in ("watermark", "snapshot"):
                if known_bounds and observed == 2499:
                    expected.append(
                        "SNAPSHOT_BEFORE_DATA_MAX:gemini" if binding == "snapshot"
                        else "WATERMARK_BEFORE_DATA_MAX:gemini"
                    )
                if consistent and accepted != "a" * 64:
                    expected.append(
                        "SOURCE_SNAPSHOT_ACCEPTED_SET_MISMATCH:gemini"
                        if binding == "snapshot" else "ACCEPTED_SET_MISMATCH:gemini"
                    )
            before = copy.deepcopy(raw)
            result = evaluate(raw)
            with self.subTest(binding=binding, observed=observed, accepted=accepted,
                              consistent=consistent, known_bounds=known_bounds):
                self.assertEqual(result["blockers"], expected)
                self.assertEqual(result["state"], "BLOCKED" if expected else "READY_FOR_RUNTIME_GATES")
                self.assertEqual(result["source_currentness_modes"], {"gemini": modes[binding]})
                self.assertEqual(result["rollback_generations"], {"gemini-0001": None, "gemini-0002": "d" * 64})
                self.assertEqual(raw, before)
            checked += 1
        self.assertEqual(checked, 128)

    def test_repository_and_qa_evidence_is_independent_of_manifest(self):
        cases = [
            ([], qa_state(), ["REPO_HEAD_INVALID", "REPO_BRANCH_INVALID", "WORKTREE_DIRTY"]),
            ({"head": "invalid", "branch": "", "clean": False}, qa_state(),
             ["REPO_HEAD_INVALID", "REPO_BRANCH_INVALID", "WORKTREE_DIRTY"]),
            (repo_state(), {"status": "PASS", "exit_code": 1, "output_sha256": "9" * 64},
             ["CANONICAL_QA_NOT_PASS"]),
            (repo_state(), {"status": "PASS", "exit_code": 0, "output_sha256": "bad"},
             ["CANONICAL_QA_NOT_PASS"]),
            (repo_state(head="1" * 40), qa_state(), ["SOURCE_COMMIT_HEAD_MISMATCH"]),
        ]
        for repo, qa, expected in cases:
            with self.subTest(repo=repo, qa=qa):
                result = evaluate(manifest(), repo, qa)
                self.assertEqual(result["state"], "BLOCKED")
                self.assertEqual(result["blockers"], expected)

    def test_invalid_envelope_preserves_blocker_order_and_empty_receipt_fields(self):
        receipt = readiness.evaluate_serving_promotion_readiness(
            [], repo_state=None, qa_state=None,
        )
        self.assertEqual(receipt["blockers"], [
            "REPO_HEAD_INVALID", "REPO_BRANCH_INVALID", "WORKTREE_DIRTY",
            "CANONICAL_QA_NOT_PASS", "INPUT_NOT_OBJECT",
        ])
        self.assertIsNone(receipt["source_commit"])
        for field in ("source_watermarks", "source_snapshots", "replacement_shards", "unchanged_catalog"):
            self.assertEqual(receipt[field], [])
        self.assertEqual(receipt["rollback_generations"], {})
        self.assertEqual(receipt["source_currentness_modes"], {})
        raw = manifest()
        del raw["source_commit"]
        raw["schema"] = "invalid"
        result = evaluate(raw)
        self.assertEqual(result["blockers"], [
            "INPUT_KEYS_MISMATCH", "INPUT_SCHEMA_UNSUPPORTED", "SOURCE_COMMIT_INVALID",
        ])

    def test_multiple_providers_and_duplicate_blockers(self):
        raw = manifest()
        gemini = replacement("gemini-0001", "g", None)
        gemini["provider"] = "gemini"
        raw["replacement_shards"] = [gemini, *raw["replacement_shards"]]
        raw["source_snapshots"] = [{
            "provider": "gemini", "source_scope": "GEMINI_APPS_ACTIVITY",
            "observed_through": 1999, "basis": "provider_takeout_request_receipt",
            "accepted_set_sha256": "a" * 64,
        }]
        raw["source_watermarks"][0]["observed_through"] = 2499
        result = evaluate(raw)
        self.assertEqual(result["blockers"], [
            "SNAPSHOT_BEFORE_DATA_MAX:gemini", "WATERMARK_BEFORE_DATA_MAX:chatgpt",
        ])
        self.assertEqual(list(result["source_currentness_modes"]), ["chatgpt", "gemini"])
        self.assertEqual([r["shard_id"] for r in result["replacement_shards"]],
                         ["chatgpt-0001", "chatgpt-0002", "gemini-0001"])
        raw = manifest()
        shard = raw["replacement_shards"][0]
        shard["state"] = "BUILDING"
        raw["replacement_shards"] = [shard, copy.deepcopy(shard), copy.deepcopy(shard)]
        result = evaluate(raw)
        self.assertEqual(result["blockers"], [
            "GENERATION_NOT_READY:chatgpt-0001", "DUPLICATE_SHARD_ID:chatgpt-0001",
        ])
