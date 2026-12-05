"""Bind a verified MaxSim source to exact Neon materializer generations."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.corpus_store import ingest_artifact
from session_search.maxsim_index import MaxSimIndex
from session_search.maxsim_operator import refresh
from session_search.maxsim_source_roster import build_source_roster
from session_search.neon_materializer import build_source_manifest, load_source_rows
from test_corpus_store import _message, _write_capture
import test_corpus_store as corpus_fixtures
from session_search.deepseek_export import materialize_export
from test_maxsim_operator import Encoder
from test_maxsim_index import FakeMaxSim


class SourceRosterTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.root = root
        self.corpus = root / "corpus"
        self.receipts = root / "receipts"
        trace = _message("trace", "unused", 2.5)
        trace["content"] = {"content_type": "code", "text": "trace only"}
        for name, messages in [
            ("one", [_message("m1", "100", 1.0), _message("m2", "200", 2.0), trace]),
            ("two", [_message(None, "100", 3.0)]),
        ]:
            ingest_artifact(_write_capture(root / (name + ".zip"), name, messages), self.corpus)
        self.index = MaxSimIndex(
            FakeMaxSim(),
            NoOpTracerProvider().get_tracer("test"),
            NoOpMeterProvider().get_meter("test"),
        )
        refresh(self.corpus, self.receipts, self.index, Encoder())
        self.ready = json.loads(next(self.receipts.glob("maxsim-ready-*.json")).read_text())
        self.manifest = build_source_manifest(
            self.corpus, provider="chatgpt", shard_id="chatgpt-0001"
        )
        self.shard = {
            "provider": "chatgpt", "shard_id": "chatgpt-0001", "state": "READY",
            "generation_id": self.manifest["generation_id"],
        }

    def build(self, shards):
        return build_source_roster(self.corpus, self.receipts, shards)

    def test_exact_generation_binding_preserves_all_occurrences_without_text(self):
        roster = self.build([self.shard])
        self.assertEqual(roster, self.build([self.shard]))
        self.assertEqual(roster["maxsim_generation"], self.ready["generation"])
        self.assertNotEqual(roster["maxsim_generation"], self.shard["generation_id"])
        self.assertEqual(roster["occurrence_count"], 3)
        key = hashlib.sha256(b"100").hexdigest()
        rows = roster["by_text_sha"][key]
        self.assertEqual(len(rows), 2)
        _, messages = load_source_rows(
            self.corpus, provider="chatgpt", shard_id="chatgpt-0001"
        )
        expected = {(sid, ordinal, mid) for sid, ordinal, mid, *rest in messages if rest[-1] == "100"}
        self.assertEqual({(r["session_id"], r["ordinal"], r["message_id"]) for r in rows}, expected)
        for row in rows:
            self.assertEqual(row["generation_id"], self.shard["generation_id"])
            self.assertEqual(row["text_sha"], key)
        serialized = json.dumps(roster)
        self.assertNotIn('"100"', serialized)
        self.assertNotIn('"200"', serialized)
        self.assertNotIn('"text"', serialized)
        self.assertIn("trace", {row[4] for row in messages})
        self.assertNotIn(hashlib.sha256(b"trace only").hexdigest(), roster["by_text_sha"])

    def test_rejects_stale_unready_duplicate_or_missing_binding(self):
        for shards in [
            [{**self.shard, "generation_id": "b" * 64}],
            [{**self.shard, "state": "BUILDING"}],
            [self.shard, self.shard],
            [],
        ]:
            with self.subTest(shards=shards), self.assertRaisesRegex(ValueError, "SOURCE_ROSTER_"):
                self.build(shards)

    def test_missing_shard_is_not_complete_even_when_content_keys_match(self):
        source = corpus_fixtures.CorpusStatusTest()._write_deepseek_source(self.root)
        doc = json.loads(source.read_text())
        doc[0]["mapping"]["u1"]["message"]["fragments"][0]["content"] = "100"
        source.write_text(json.dumps(doc))
        artifact = materialize_export(source, self.root / "deep-out")[0]
        ingest_artifact(artifact, self.corpus)
        refresh(self.corpus, self.receipts, self.index, Encoder())
        shards = []
        for provider in ("chatgpt", "deepseek"):
            shard_id = provider + "-0001"
            manifest = build_source_manifest(self.corpus, provider=provider, shard_id=shard_id)
            shards.append({"provider": provider, "shard_id": shard_id, "state": "READY",
                           "generation_id": manifest["generation_id"]})
        with self.assertRaisesRegex(ValueError, "SOURCE_ROSTER_INCOMPLETE"):
            self.build(shards[:1])
        result = self.build(shards)
        self.assertEqual(result, self.build(list(reversed(shards))))
        self.assertEqual(result["occurrence_count"], 4)
        self.assertEqual(len(result["by_text_sha"]), 2)
        key = hashlib.sha256(b"100").hexdigest()
        self.assertEqual({row["shard_id"] for row in result["by_text_sha"][key]},
                         {"chatgpt-0001", "deepseek-0001"})

    def test_cohort_binds_to_full_neon_generation_without_indexing_other_messages(self):
        full = self.root / "full"
        for name in ("one", "two"):
            ingest_artifact(self.root / (name + ".zip"), full)
        ingest_artifact(_write_capture(self.root / "extra.zip", "extra", [
            _message("m1", "other text", 4.0),
        ]), full)
        manifest = build_source_manifest(full, provider="chatgpt", shard_id="chatgpt-0001")
        shard = {**self.shard, "generation_id": manifest["generation_id"]}
        from session_search.shard_bundle import build_bundle
        bundle = self.root / "source.zip"
        build_bundle(full, provider="chatgpt", shard_id="chatgpt-0001", output_path=bundle)
        result = build_source_roster(self.corpus, self.receipts, [shard],
                                     neon_bundles={"chatgpt-0001": bundle})
        self.assertEqual(result["occurrence_count"], 3)
        self.assertEqual(len(result["by_text_sha"]), 2)
        self.assertEqual(result["neon_shards"][0]["generation_id"], manifest["generation_id"])
        self.assertNotIn(hashlib.sha256(b"other text").hexdigest(), result["by_text_sha"])

    def test_requires_existing_matching_maxsim_ready(self):
        next(self.receipts.glob("maxsim-ready-*.json")).unlink()
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.build([self.shard])


if __name__ == "__main__":
    unittest.main()
