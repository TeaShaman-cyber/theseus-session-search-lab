"""Cloud staging reuses the canonical index and checkpoint format."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.corpus_store import ingest_artifact
from session_search.maxsim_index import MaxSimIndex
from session_search.maxsim_operator import refresh
from session_search.semantic_generation import capture_bound_generation
from session_search.shard_bundle import build_bundle
from session_search.maxsim_cloud_refresh import prepare_plan, stage_from_neon
from test_corpus_store import _message, _write_capture
from test_maxsim_operator import Encoder
from test_maxsim_index import FakeMaxSim


class Reader:
    def __init__(self, pin, texts):
        self.pin = {k: pin[k] for k in ("shard_id", "generation_id", "provider")}
        self.texts = {hashlib.sha256(t.encode()).hexdigest(): t for t in texts}
        self.read_keys = []
        self.read_batches = []

    def read(self, keys):
        self.read_batches.append(tuple(keys))
        self.read_keys.extend(keys)
        return {key: self.texts[key] for key in keys}


class CloudRefreshTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.corpus = self.root / "corpus"
        self.receipts = self.root / "receipts"
        self.inputs = self.root / "inputs"
        self.inputs.mkdir(mode=0o700)
        self.transport = FakeMaxSim()
        self.index = MaxSimIndex(
            self.transport,
            NoOpTracerProvider().get_tracer("test"),
            NoOpMeterProvider().get_meter("test"),
        )
        self.ingest("one", ["100", "200", "100"])
        refresh(self.corpus, self.receipts, self.index, Encoder(), provider="chatgpt")
        self.previous = json.loads(next(self.receipts.glob("maxsim-ready-*.json")).read_text())["generation"]
        self.ingest("two", ["300"])
        self.plan, _ = capture_bound_generation(self.corpus, provider="chatgpt")
        bundle = self.inputs / "source.zip"
        manifest = build_bundle(self.corpus, provider="chatgpt", shard_id="chatgpt-0001", output_path=bundle)
        pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        self.doc = prepare_plan(self.plan, [pin], {"chatgpt-0001": bundle})
        self.readers = {"chatgpt-0001": Reader(pin, ["100", "200", "300"])}

    def ingest(self, name, texts):
        ingest_artifact(_write_capture(
            self.root / (name + ".zip"), name,
            [_message(str(i), t, float(i + 1)) for i, t in enumerate(texts)],
        ), self.corpus)

    def stage(self, encoder, **kw):
        return stage_from_neon(self.doc, self.doc["plan_sha256"], self.readers,
                               self.inputs, self.receipts, self.index, encoder,
                               previous_generation=self.previous, **kw)

    def test_metadata_only_resume_matches_local_manifest_without_reencoding_old_texts(self):
        self.assertNotIn('"300"', json.dumps(self.doc))
        self.assertNotIn('"text"', json.dumps(self.doc))
        encoder = Encoder()
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            self.assertEqual(self.stage(encoder, max_batches=1)["status"], "BUILDING")
            result = self.stage(encoder)
        self.assertEqual(result["status"], "STAGED_VERIFIED")
        self.assertEqual(result["distinct"], 3)
        self.assertEqual(encoder.encoded, ["300"])
        self.assertEqual(self.readers["chatgpt-0001"].read_keys,
                         [hashlib.sha256(b"300").hexdigest()])
        self.assertFalse((self.receipts / f"maxsim-ready-{self.doc['generation']}.json").exists())
        local = refresh(self.corpus, self.receipts, self.index, Encoder(), provider="chatgpt")
        self.assertEqual(local["status"], "READY")
        self.assertEqual(local["encoded"], 0)

    def test_cloud_stage_batches_only_missing_source_texts(self):
        fresh = [str(400 + i) for i in range(55)]
        self.ingest("batch", fresh)
        plan, _ = capture_bound_generation(self.corpus, provider="chatgpt")
        bundle = self.inputs / "batch-source.zip"
        manifest = build_bundle(self.corpus, provider="chatgpt", shard_id="chatgpt-0001", output_path=bundle)
        pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        doc = prepare_plan(plan, [pin], {"chatgpt-0001": bundle})
        reader = Reader(pin, ["100", "200", "300", *fresh])
        encoder = Encoder()
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 64):
            result = stage_from_neon(doc, doc["plan_sha256"], {"chatgpt-0001": reader},
                                     self.inputs, self.receipts, self.index, encoder,
                                     previous_generation=self.previous, max_batches=1)
        self.assertEqual(result["status"], "STAGED_VERIFIED")
        self.assertEqual(result["distinct"], 58)
        self.assertEqual(len(encoder.encoded), 56)
        self.assertEqual([len(batch) for batch in reader.read_batches], [50, 6])
        self.assertEqual(len(reader.read_keys), 56)

    def test_wrong_trusted_digest_or_pin_fails_before_index_mutation(self):
        before = len(self.transport.calls)
        with self.assertRaisesRegex(ValueError, "CLOUD_PLAN"):
            stage_from_neon(self.doc, "0" * 64, self.readers, self.inputs,
                            self.receipts, self.index, Encoder(), previous_generation=self.previous)
        self.readers["chatgpt-0001"].pin["generation_id"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "CLOUD_SOURCE_PIN"):
            self.stage(Encoder())
        self.assertEqual(len(self.transport.calls), before)

    def test_wrong_original_never_encodes_or_publishes_manifest(self):
        reader = self.readers["chatgpt-0001"]
        reader.texts[hashlib.sha256(b"300").hexdigest()] = "wrong"
        encoder = Encoder()
        with self.assertRaisesRegex(ValueError, "SOURCE_READBACK"):
            self.stage(encoder)
        self.assertEqual(encoder.encoded, [])
        self.assertFalse((self.receipts / f"maxsim-encoded-{self.doc['generation']}.json").exists())

    def test_cloud_repairs_missing_checkpoint_after_reader_failure(self):
        from session_search.maxsim_matrix import matrix_point_id
        from session_search.maxsim_manifest import _read
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            self.assertEqual(self.stage(Encoder(), max_batches=1)["status"], "BUILDING")
            checkpoint = next(self.receipts.glob(f"maxsim-stage-{self.doc['generation']}-*.json"))
            row = _read(checkpoint)["rows"][0]
            key = row["text_sha"]
            self.transport.points.pop(matrix_point_id(key))
            reader = self.readers["chatgpt-0001"]
            original = reader.read

            def unavailable(keys):
                if key in keys:
                    raise RuntimeError("SOURCE_UNAVAILABLE")
                return original(keys)

            with patch.object(reader, "read", side_effect=unavailable):
                with self.assertRaisesRegex(RuntimeError, "SOURCE_UNAVAILABLE"):
                    self.stage(Encoder())
            manifest = self.receipts / f"maxsim-encoded-{self.doc['generation']}.json"
            self.assertFalse(manifest.exists())
            result = self.stage(Encoder())
            self.assertEqual(result["status"], "STAGED_VERIFIED")
            self.assertIn(key, reader.read_keys)
            self.assertIn(row, _read(manifest)["rows"])
            self.assertFalse((self.receipts / f"maxsim-ready-{self.doc['generation']}.json").exists())

    def test_prepare_rejects_hash_that_cannot_fit_existing_neon_lookup(self):
        self.ingest("many", ["repeated"] * 257)
        plan, _ = capture_bound_generation(self.corpus, provider="chatgpt")
        bundle = self.inputs / "many.zip"
        manifest = build_bundle(self.corpus, provider="chatgpt", shard_id="chatgpt-0001", output_path=bundle)
        pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        with self.assertRaisesRegex(ValueError, "CLOUD_PLAN_LOOKUP_LIMIT"):
            prepare_plan(plan, [pin], {"chatgpt-0001": bundle})

    def test_prepare_valid_occurrence_boundary_and_byte_limit(self):
        self.ingest("boundary", ["short"] * 256)
        plan, _ = capture_bound_generation(self.corpus, provider="chatgpt")
        bundle = self.inputs / "boundary.zip"
        manifest = build_bundle(self.corpus, provider="chatgpt", shard_id="chatgpt-0001", output_path=bundle)
        pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        doc = prepare_plan(plan, [pin], {"chatgpt-0001": bundle})
        self.assertIn(hashlib.sha256(b"short").hexdigest(), doc["shards"][0]["keys"])
        self.ingest("oversize", ["x" * 262145])
        oversized, _ = capture_bound_generation(self.corpus, provider="chatgpt")
        large = self.inputs / "oversize.zip"
        manifest = build_bundle(self.corpus, provider="chatgpt", shard_id="chatgpt-0001", output_path=large)
        pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        with self.assertRaisesRegex(ValueError, "CLOUD_PLAN_LOOKUP_LIMIT"):
            prepare_plan(oversized, [pin], {"chatgpt-0001": large})

    def test_local_reader_exact_batch_limits(self):
        from session_search.maxsim_cloud_refresh import _LocalPlanReader
        texts = {hashlib.sha256(str(i).encode()).hexdigest(): str(i) for i in range(51)}
        pin = self.doc["shards"][0]
        reader = _LocalPlanReader(pin, texts)
        keys = list(texts)
        self.assertEqual(reader.read(keys[:50]), {k: texts[k] for k in keys[:50]})
        for invalid in ([], keys):
            with self.assertRaisesRegex(ValueError, "LOCAL_SOURCE_KEYS"):
                reader.read(invalid)

    def test_multi_provider_plan_reuses_shared_text_without_losing_source_pins(self):
        from session_search.deepseek_export import materialize_export
        from session_search.maxsim_cloud_refresh import validate_plan
        import test_corpus_store as fixtures

        source = fixtures.CorpusStatusTest()._write_deepseek_source(self.root)
        rows = json.loads(source.read_text())
        rows[0]["mapping"]["u1"]["message"]["fragments"][0]["content"] = "100"
        second = json.loads(json.dumps(rows[0]))
        second["id"] = "deep-second"
        second["mapping"]["u1"]["message"]["fragments"][0]["content"] = "400"
        source.write_text(json.dumps(rows + [second]))
        for artifact in materialize_export(source, self.root / "deep-out"):
            ingest_artifact(artifact, self.corpus)
        plan, _ = capture_bound_generation(self.corpus)
        self.assertEqual(len(plan.keys), 4)
        self.assertEqual(plan.occurrences, 6)
        pins = []
        bundles = {}
        readers = {}
        for provider, texts in (("chatgpt", ["100", "200", "300"]), ("deepseek", ["100", "400"])):
            name = provider + "-0001"
            bundle = self.inputs / (name + ".zip")
            manifest = build_bundle(self.corpus, provider=provider, shard_id=name, output_path=bundle)
            pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
            pin["state"] = "READY"
            pins.append(pin)
            bundles[name] = bundle
            readers[name] = Reader(pin, texts)
        doc = prepare_plan(plan, pins, bundles)
        bound, observed, assigned = validate_plan(doc, doc["plan_sha256"])
        self.assertEqual(bound.keys, plan.keys)
        self.assertEqual(set(observed), set(bundles))
        self.assertEqual(len(assigned), 4)
        self.assertEqual(doc, prepare_plan(plan, list(reversed(pins)), bundles))
        from session_search.maxsim_cloud_refresh import local_plan_readers
        local_readers = local_plan_readers(bound, observed, assigned, self.corpus)
        self.assertEqual(set(local_readers), set(readers))
        for name, local in local_readers.items():
            keys = [k for k in bound.keys if assigned[k] == name]
            self.assertEqual(local.pin, readers[name].pin)
            self.assertEqual(local.read(keys), readers[name].read(keys))
            foreign = next(k for k in bound.keys if assigned[k] != name)
            with self.assertRaisesRegex(ValueError, "LOCAL_SOURCE_KEYS"):
                local.read([foreign])
            with self.assertRaisesRegex(ValueError, "LOCAL_SOURCE_KEYS"):
                local.read([keys[0], keys[0]])

        encoder = Encoder()
        result = stage_from_neon(doc, doc["plan_sha256"], readers, self.inputs,
                                 self.receipts, self.index, encoder,
                                 previous_generation=self.previous)
        self.assertEqual(result["status"], "STAGED_VERIFIED")
        self.assertEqual(set(encoder.encoded), {"300", "400"})
        self.assertEqual(len(encoder.encoded), 2)
        self.assertEqual(result["occurrences"], 6)
        self.assertFalse((self.receipts / f"maxsim-ready-{doc['generation']}.json").exists())

    def test_historical_bundle_admitted_only_when_current_projection_matches(self):
        from session_search.deepseek_export import materialize_export
        from session_search.maxsim_cloud_refresh import prepare_plan_from_corpus
        import test_corpus_store as fixtures

        historical = self.inputs / "source.zip"
        old_pin = self.doc["shards"][0]
        pin = {k: old_pin[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        source = fixtures.CorpusStatusTest()._write_deepseek_source(self.root)
        for artifact in materialize_export(source, self.root / "other-provider"):
            ingest_artifact(artifact, self.corpus)
        plan, _ = capture_bound_generation(self.corpus)
        deep = self.inputs / "deep.zip"
        manifest = build_bundle(self.corpus, provider="deepseek", shard_id="deepseek-0001", output_path=deep)
        other = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        other["state"] = "READY"
        bundles = {"chatgpt-0001": historical, "deepseek-0001": deep}
        with self.assertRaisesRegex(ValueError, "CLOUD_PLAN_SOURCE"):
            prepare_plan(plan, [pin, other], bundles)
        qualified = prepare_plan_from_corpus(self.corpus, [pin, other], bundles)
        self.assertEqual(qualified["source"], plan.receipt())
        self.assertEqual(qualified["shards"][0]["generation_id"], pin["generation_id"])
        self.assertEqual(qualified["shards"][1]["generation_id"], other["generation_id"])
        with self.assertRaisesRegex(ValueError, "CLOUD_PLAN_CATALOG"):
            prepare_plan_from_corpus(self.corpus, [pin], {"chatgpt-0001": historical})

    def test_historical_bundle_with_same_roster_and_count_but_changed_projection_rejected(self):
        from session_search.maxsim_cloud_refresh import prepare_plan_from_corpus

        other = self.root / "altered-corpus"
        for name, texts in (("one", ["200", "100", "100"]), ("two", ["300"])):
            artifact = _write_capture(self.root / ("altered-" + name + ".zip"), name,
                [_message(str(i), t, float(i + 1)) for i, t in enumerate(texts)])
            ingest_artifact(artifact, other)
        current, _ = capture_bound_generation(other)
        self.assertEqual(current.keys, self.plan.keys)
        self.assertEqual(current.occurrences, self.plan.occurrences)
        pin = {k: self.doc["shards"][0][k] for k in
               ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        with self.assertRaisesRegex(ValueError, "CLOUD_PLAN_PROJECTION"):
            prepare_plan_from_corpus(other, [pin], {"chatgpt-0001": self.inputs / "source.zip"})
