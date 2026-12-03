"""Synthetic receipt contracts; no runtime promotion or checkpoint operations."""
import copy
import hashlib
import itertools
import json
import unittest
from pathlib import Path

from session_search.refresh_handoff_candidate import prepare_recovery_handoff


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


def membership(artifacts):
    core = {
        "schema": "theseus.session-search-accepted-membership.v1",
        "scope": "synthetic:fixture",
        "currentness": "UNKNOWN_WITHOUT_SOURCE_WATERMARK",
        "verification_level": "projection_consistency",
        "members": [{"artifact_sha256": sha, "ledger_sha256": "f" * 64}
                    for sha in sorted(artifacts)],
        "accepted_set_sha256": hashlib.sha256(
            "".join(sha + "\n" for sha in sorted(artifacts)).encode()).hexdigest(),
    }
    return {**core, "snapshot_sha256": digest(core)}


def fixture():
    previous = membership(["a" * 64])
    current = membership(["a" * 64, "b" * 64])
    delta = dict(schema="theseus.session-search-rederived-session-delta.v1",
                 status="REDERIVED", scope=previous["scope"],
                 baseline_verification="rederived_under_current_contract",
                 current_verification="full_derivation", currentness=previous["currentness"],
                 previous_snapshot_sha256=previous["snapshot_sha256"],
                 previous_accepted_set_sha256=previous["accepted_set_sha256"],
                 current_accepted_set_sha256=current["accepted_set_sha256"],
                 current_membership=current, added=["a"], changed=["β"], removed=["z"])
    replacements = [
        dict(provider="fixture", shard_id=s, generation_id=g * 64,
             source_manifest_sha256="c" * 64, bundle_sha256=g * 64,
             accepted_set_sha256=current["accepted_set_sha256"],
             session_count=2, message_count=4, state="READY")
        for s, g in (("fixture-1", "1"), ("fixture-2", "2"))
    ]
    unchanged = [dict(provider="other", shard_id="other-1", generation_id="3" * 64, state="READY")]
    promotion = dict(schema="theseus.session-search-serving-promotion-readiness-receipt.v1",
                     state="READY_FOR_RUNTIME_GATES", blockers=[],
                     replacement_shards=replacements, unchanged_catalog=unchanged)
    return dict(provider="fixture", previous=previous, delta=delta, promotion=promotion,
                catalog=copy.deepcopy(replacements + unchanged),
                bundle_paths={r["shard_id"]: Path(r["shard_id"] + ".zip") for r in replacements})


class RecoveryHandoffContract(unittest.TestCase):
    def execute(self, args, assignments=(("a",), ("β",)), receipt_changes=None):
        calls = []
        rows = {r["shard_id"]: r for r in args["promotion"]["replacement_shards"]}

        def verify(path, *, expected_bundle_sha256, session_ids):
            shard = path.stem
            calls.append(shard)
            self.assertEqual(expected_bundle_sha256, rows[shard]["bundle_sha256"])
            self.assertEqual(session_ids, sorted(set(
                args["delta"]["added"] + args["delta"]["changed"] + args["delta"]["removed"])))
            receipt = {**rows[shard], "status": "VERIFIED", **(receipt_changes or {})}
            return receipt, assignments[int(shard[-1]) - 1]

        before = copy.deepcopy(args)
        try:
            return prepare_recovery_handoff(**args, verify_selection=verify), calls
        finally:
            self.assertEqual(args, before)

    def test_exact_placement_and_digest_model(self):
        # Exhaustive allocation of the two changed sessions and one removed
        # session across two disjoint synthetic shard results.
        for left, right in itertools.product(range(4), repeat=2):
            sessions = ("a", "β")
            assignments = tuple(tuple(s for i, s in enumerate(sessions) if mask & (1 << i))
                                for mask in (left, right))
            args = fixture()
            with self.subTest(left=left, right=right):
                if left & right:
                    with self.assertRaisesRegex(ValueError, "^PLACEMENT_CONFLICT$"):
                        self.execute(args, assignments)
                elif left | right != 3:
                    with self.assertRaisesRegex(ValueError, "^PLACEMENT_MISSING$"):
                        self.execute(args, assignments)
                else:
                    result, calls = self.execute(args, assignments)
                    rows = args["promotion"]["replacement_shards"]
                    expected = []
                    for i, sid in enumerate(sessions):
                        row = rows[0 if left & (1 << i) else 1]
                        expected.append({"session_id": sid, "change": ("ADDED", "CHANGED")[i],
                                         **{k: row[k] for k in ("shard_id", "generation_id",
                                                               "source_manifest_sha256", "bundle_sha256")}})
                    core = {k: v for k, v in result.items() if k != "candidate_sha256"}
                    self.assertEqual(result["candidate_sha256"], digest(core))
                    self.assertEqual(result["promotion_receipt_sha256"], digest(args["promotion"]))
                    self.assertEqual(result["selected"], expected)
                    self.assertEqual(result["removed"], ["z"])
                    self.assertEqual(result["previous_membership"], args["previous"])
                    self.assertEqual(result["current_membership"], args["delta"]["current_membership"])
                    self.assertEqual(result["status"], "HANDOFF_CANDIDATE")
                    self.assertFalse(result["checkpoint_advanced"])
                    self.assertEqual(calls, ["fixture-1", "fixture-2"])
        for bad in ("z", "unexpected"):
            with self.assertRaisesRegex(ValueError, "^PLACEMENT_CONFLICT$"):
                self.execute(fixture(), (("a", bad), ("β",)))

    def test_delta_binding_and_session_partitions(self):
        for field in ("schema", "status", "scope", "baseline_verification",
                      "current_verification", "currentness", "previous_snapshot_sha256",
                      "previous_accepted_set_sha256", "current_accepted_set_sha256"):
            args = fixture()
            args["delta"][field] = "invalid"
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "^DELTA_BINDING_MISMATCH$"):
                self.execute(args)
        for group in ("added", "changed", "removed"):
            for bad in (None, [""], [1], ["b", "a"], ["a", "a"]):
                args = fixture()
                args["delta"][group] = bad
                with self.subTest(group=group, bad=bad), self.assertRaisesRegex(ValueError, "^DELTA_SESSION_IDS_INVALID$"):
                    self.execute(args)
        for first, second in itertools.combinations(("added", "changed", "removed"), 2):
            args = fixture()
            args["delta"][first] = args["delta"][second]
            with self.assertRaisesRegex(ValueError, "^DELTA_SESSION_IDS_OVERLAP$"):
                self.execute(args)

    def test_promotion_catalog_and_custody_requirements(self):
        cases = [
            ("schema", "invalid", "PROMOTION_NOT_READY"),
            ("state", "BLOCKED", "PROMOTION_NOT_READY"),
            ("blockers", ["synthetic"], "PROMOTION_NOT_READY"),
            ("replacement_shards", [], "FULL_PROVIDER_REPLACEMENT_REQUIRED"),
        ]
        for key, value, reason in cases:
            args = fixture()
            args["promotion"][key] = value
            with self.assertRaisesRegex(ValueError, "^" + reason + "$"):
                self.execute(args)
        args = fixture()
        args["promotion"]["replacement_shards"][0]["provider"] = "other"
        with self.assertRaisesRegex(ValueError, "^FULL_PROVIDER_REPLACEMENT_REQUIRED$"):
            self.execute(args)
        for key, value, reason in (
            ("catalog", [], "CATALOG_MISMATCH"),
            ("bundle_paths", {}, "BUNDLE_PATH_SET_MISMATCH"),
        ):
            args = fixture()
            args[key] = value
            with self.assertRaisesRegex(ValueError, "^" + reason + "$"):
                self.execute(args)
        args = fixture()
        args["catalog"][0]["state"] = "BUILDING"
        with self.assertRaisesRegex(ValueError, "^CATALOG_INVALID$"):
            self.execute(args)
        for key in ("status", "provider", "shard_id", "generation_id", "source_manifest_sha256",
                    "bundle_sha256", "accepted_set_sha256", "session_count", "message_count"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "^BUNDLE_PROMOTION_MISMATCH$"):
                self.execute(fixture(), receipt_changes={key: "invalid"})

    def test_membership_validation_precedes_delta_and_promotion(self):
        args = fixture()
        args["previous"]["snapshot_sha256"] = "0" * 64
        args["delta"]["schema"] = "invalid"
        args["promotion"]["state"] = "BLOCKED"
        with self.assertRaisesRegex(ValueError, "^MEMBERSHIP_SNAPSHOT_DIGEST_MISMATCH$"):
            self.execute(args)
