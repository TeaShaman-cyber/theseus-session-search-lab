"""Private metadata-only preflight, not a proof of live matrix integrity."""
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from session_search.maxsim_cloud_refresh import SCHEMA, compare_plans
from session_search.maxsim_cli import main
from session_search.maxsim_manifest import generation_id
from session_search.semantic_generation import _build_plan, _digest


def plan_for(texts, *, pin="a", accepted="one"):
    rows = [
        dict(text=text, session_id="synthetic", session_title="test",
             session_coverage="complete", session_coverage_reason=None,
             ordinal=i, message_id=str(i), local_identity=str(i),
             canonical_message_sha256=hashlib.sha256(text.encode()).hexdigest(),
             role="user", content_type="text", search_class="dialogue",
             create_time=None, provider_order=i)
        for i, text in enumerate(texts)
    ]
    source = _build_plan(hashlib.sha256(accepted.encode()).hexdigest(), rows)
    doc = {"schema": SCHEMA, "source": source.receipt(),
           "generation": generation_id(source),
           "shards": [{"provider": "chatgpt", "shard_id": "chatgpt-0001",
                       "generation_id": pin * 64, "source_manifest_sha256": pin * 64,
                       "keys": list(source.keys)}]}
    return {**doc, "plan_sha256": _digest(doc)}


class DeltaTest(unittest.TestCase):
    def compare(self, previous, target):
        return compare_plans(target, target["plan_sha256"],
                             previous, previous["plan_sha256"])

    def test_exact_same_plan_needs_no_new_generation(self):
        doc = plan_for(["one", "two"])
        result = self.compare(doc, copy.deepcopy(doc))
        self.assertEqual(result["status"], "UNCHANGED_PLAN")
        self.assertEqual(result["shared"], 2)
        self.assertEqual(result["new"], 0)
        self.assertEqual(result["retired"], 0)
        self.assertFalse(result["occurrence_changed"])
        self.assertEqual(result["verification_level"], "plan_metadata_only")

    def test_new_and_retired_texts_counted_not_reencoded(self):
        old = plan_for(["one", "two"])
        new = plan_for(["two", "three"], pin="b", accepted="two")
        result = self.compare(old, new)
        self.assertEqual(result["status"], "REFRESH_REQUIRED")
        self.assertEqual((result["shared"], result["new"], result["retired"]), (1, 1, 1))
        self.assertTrue(result["accepted_set_changed"])
        self.assertTrue(result["occurrence_changed"])
        self.assertEqual(result["shards_changed"], 1)

    def test_duplicate_occurrence_requires_new_generation_without_new_text(self):
        old = plan_for(["one", "two"])
        new = plan_for(["one", "two", "one"], pin="b", accepted="two")
        result = self.compare(old, new)
        self.assertEqual(result["status"], "REFRESH_REQUIRED")
        self.assertEqual((result["shared"], result["new"], result["retired"]), (2, 0, 0))
        self.assertEqual(result["occurrence_delta"], 1)
        self.assertTrue(result["occurrence_changed"])

    def test_same_generation_different_pin_is_not_unchanged_or_safe_rebind(self):
        with self.assertRaisesRegex(ValueError, "CLOUD_DELTA_GENERATION_CONFLICT"):
            self.compare(plan_for(["one"]), plan_for(["one"], pin="b"))

    def test_both_independent_digests_are_required(self):
        old = plan_for(["one"])
        new = plan_for(["one", "two"], pin="b")
        for a,b in (("0"*64, old["plan_sha256"]), (new["plan_sha256"], "0"*64)):
            with self.assertRaisesRegex(ValueError, "CLOUD_PLAN_DIGEST"):
                compare_plans(new, a, old, b)

    def test_cli_needs_no_backend_or_corpus(self):
        doc = plan_for(["one"])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"plan.json"
            path.write_text(json.dumps(doc))
            path.chmod(0o600)
            out = io.StringIO()
            args = ["cloud-plan-delta", "--source-plan", str(path),
                    "--plan-sha256", doc["plan_sha256"],
                    "--previous-plan", str(path),
                    "--previous-plan-sha256", doc["plan_sha256"]]
            with (patch.dict("os.environ", {}, clear=True),
                  patch("session_search.maxsim_cli._index_from_env") as index,
                  patch("session_search.maxsim_cli._encoder_from_env") as encoder,
                  patch("session_search.maxsim_cli.NeonMetadata") as store,
                  contextlib.redirect_stdout(out)):
                self.assertEqual(main(args), 0)
            index.assert_not_called()
            encoder.assert_not_called()
            store.assert_not_called()
            self.assertEqual(json.loads(out.getvalue())["status"], "UNCHANGED_PLAN")
            self.assertNotIn(doc["shards"][0]["keys"][0], out.getvalue())
