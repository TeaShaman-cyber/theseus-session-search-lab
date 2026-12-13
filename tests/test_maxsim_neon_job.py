"""The Job uses an ephemeral mirror, not a persistent VM filesystem."""
import json
import unittest
from unittest.mock import patch

from session_search.maxsim_neon_job import run_job
import test_maxsim_cloud_refresh as fixtures
from test_maxsim_operator import Encoder


class MemoryLedger:
    def __init__(self):
        self.records = {}
        self.writer = None
        self.fail_append = False

    def read(self, name):
        return self.records.get(name)

    def checkpoints(self, generation):
        return {k: v for k, v in self.records.items() if k.startswith(f"maxsim-stage-{generation}-")}

    def claim(self, generation, token):
        if self.writer is not None:
            return False
        self.writer = (generation, token)
        return True

    def append(self, token, name, doc):
        if self.fail_append:
            raise RuntimeError("LEDGER_UNAVAILABLE")
        if self.writer is None or self.writer[1] != token:
            raise RuntimeError("WRITER_MISMATCH")
        if name in self.records and self.records[name] != doc:
            raise ValueError("RECORD_CONFLICT")
        self.records[name] = doc

    def release(self, token):
        if self.writer is None or self.writer[1] != token:
            return False
        self.writer = None
        return True


class NeonJobTest(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.CloudRefreshTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.ledger = MemoryLedger()
        self.gen = fixture.doc["generation"]
        self.ledger.records[f"maxsim-plan-{self.gen}.json"] = fixture.doc
        for kind in ("encoded", "ready"):
            name = f"maxsim-{kind}-{fixture.previous}.json"
            self.ledger.records[name] = json.loads((fixture.receipts / name).read_text())

    def run_stage(self, encoder, batches=1):
        f = self.fixture
        return run_job(self.ledger, self.gen, f.doc["plan_sha256"],
                       lambda pins: f.readers, lambda: f.index, lambda: encoder,
                       previous_generation=f.previous, max_batches=batches)

    def _finished_ready(self):
        from session_search.maxsim_operator import _ready_record

        result = self.run_stage(Encoder(), batches=4)
        self.assertEqual(result["status"], "STAGED_VERIFIED")
        name = f"maxsim-encoded-{self.gen}.json"
        ready_name = f"maxsim-ready-{self.gen}.json"
        self.ledger.records[ready_name] = _ready_record(self.ledger.records[name])
        return name, ready_name

    def _skip_ready(self):
        from unittest.mock import Mock

        reader, index, encoder = (Mock(side_effect=AssertionError("unexpected backend")) for _ in range(3))
        with (patch.object(self.ledger, "claim") as claim,
              patch.object(self.ledger, "release") as release,
              patch.object(self.ledger, "append") as append,
              patch.object(self.ledger, "checkpoints") as checkpoints):
            try:
                return run_job(self.ledger, self.gen, self.fixture.doc["plan_sha256"],
                               reader, index, encoder, max_batches=1, skip_ready=True)
            finally:
                for method in (reader, index, encoder, claim, release, append, checkpoints):
                    method.assert_not_called()

    def test_explicit_ready_replay_does_not_stage_or_claim(self):
        self._finished_ready()
        before = len(self.fixture.transport.calls)
        result = self._skip_ready()
        self.assertEqual(result, {"status": "READY_RECEIPT_PRESENT",
                                  "generation": self.gen,
                                  "distinct": 3,
                                  "verification_level": "plan_metadata_only"})
        self.assertEqual(len(self.fixture.transport.calls), before)
        self.assertIsNone(self.ledger.writer)

    def test_dispatch_with_complete_unpublished_manifest_never_restages(self):
        from unittest.mock import Mock

        self.run_stage(Encoder(), batches=4)
        factory = Mock(side_effect=AssertionError("unexpected backend"))
        with patch.object(self.ledger, "claim") as claim:
            result = run_job(self.ledger, self.gen, self.fixture.doc["plan_sha256"],
                             factory, factory, factory, max_batches=1,
                             skip_ready=True, skip_staged=True)
        self.assertEqual(result["status"], "ENCODED_RECEIPT_PRESENT")
        self.assertEqual(result["verification_level"], "plan_metadata_only")
        claim.assert_not_called()
        factory.assert_not_called()
        self.assertIsNone(self.ledger.writer)

    def test_completed_manifest_arriving_before_claim_does_not_restages(self):
        from unittest.mock import Mock

        self.run_stage(Encoder(), batches=4)
        name = f"maxsim-encoded-{self.gen}.json"
        encoded = self.ledger.records.pop(name)
        original_claim = self.ledger.claim

        def claim(generation, token):
            self.ledger.records[name] = encoded
            return original_claim(generation, token)

        factory = Mock(side_effect=AssertionError("unexpected index or encoder"))
        with patch.object(self.ledger, "claim", side_effect=claim):
            result = run_job(self.ledger, self.gen, self.fixture.doc["plan_sha256"],
                             lambda _: self.fixture.readers, factory, factory,
                             max_batches=1, skip_ready=True, skip_staged=True)
        self.assertEqual(result["status"], "ENCODED_RECEIPT_PRESENT")
        factory.assert_not_called()
        self.assertIsNone(self.ledger.writer)

    def test_ready_replay_requires_matching_complete_manifest(self):
        encoded_name, ready_name = self._finished_ready()
        encoded = self.ledger.records.pop(encoded_name)
        with self.assertRaisesRegex(ValueError, "MANIFEST_SCHEMA"):
            self._skip_ready()
        self.ledger.records[encoded_name] = encoded
        self.ledger.records[ready_name]["manifest_sha"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "READY_RECEIPT_MISMATCH"):
            self._skip_ready()

    def test_ready_replay_missing_ready_uses_original_staging(self):
        f = self.fixture
        encoder = Encoder()
        result = run_job(self.ledger, self.gen, f.doc["plan_sha256"],
                         lambda pins: f.readers, lambda: f.index, lambda: encoder,
                         previous_generation=f.previous, max_batches=4, skip_ready=True)
        self.assertEqual(result["status"], "STAGED_VERIFIED")
        self.assertEqual(encoder.encoded, ["300"])
        self.assertIsNone(self.ledger.writer)

    def test_new_execution_resumes_from_remote_checkpoint(self):
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            first = self.run_stage(Encoder())
            self.assertEqual(first["status"], "BUILDING")
            self.assertIsNone(self.ledger.writer)
            self.assertEqual(len(self.ledger.checkpoints(self.gen)), 1)
            encoder = Encoder()
            result = self.run_stage(encoder, 4)
        self.assertEqual(result["status"], "STAGED_VERIFIED")
        self.assertEqual(result["distinct"], 3)
        self.assertEqual(encoder.encoded, ["300"])
        self.assertIn(f"maxsim-encoded-{self.gen}.json", self.ledger.records)
        self.assertNotIn(f"maxsim-ready-{self.gen}.json", self.ledger.records)
        self.assertIsNone(self.ledger.writer)

    def test_ambiguous_checkpoint_write_leaves_claim_and_blocks_another_job(self):
        self.ledger.fail_append = True
        with self.assertRaisesRegex(RuntimeError, "LEDGER_UNAVAILABLE"):
            self.run_stage(Encoder())
        writer = self.ledger.writer
        self.assertIsNotNone(writer)
        before = len(self.fixture.transport.calls)
        with self.assertRaisesRegex(ValueError, "CLOUD_WRITER_BUSY"):
            self.run_stage(Encoder())
        self.assertEqual(self.ledger.writer, writer)
        self.assertEqual(len(self.fixture.transport.calls), before)
        self.assertNotIn(f"maxsim-ready-{self.gen}.json", self.ledger.records)

    def test_failed_readback_after_append_retains_claim_and_stops_batches(self):
        original_read = self.ledger.read
        def read(name):
            if name.startswith(f"maxsim-stage-{self.gen}-"):
                return None
            return original_read(name)
        with patch.object(self.ledger, "read", side_effect=read), patch(
                "session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            with self.assertRaisesRegex(ValueError, "CLOUD_METADATA_READBACK"):
                self.run_stage(Encoder(), batches=3)
        self.assertIsNotNone(self.ledger.writer)
        self.assertEqual(len(self.ledger.checkpoints(self.gen)), 1)
        self.assertNotIn(f"maxsim-encoded-{self.gen}.json", self.ledger.records)

    def test_cloud_checkpoint_uses_bounded_batched_qdrant_readback(self):
        f = self.fixture
        f.transport.calls.clear()
        result = self.run_stage(Encoder())
        self.assertEqual(result["status"], "STAGED_VERIFIED")
        reads = [c[2]["ids"] for c in f.transport.calls if c[1] == "/points?consistency=all"]
        self.assertEqual(len(reads), 2)
        self.assertEqual([len(ids) for ids in reads], [3, 3])
        self.assertEqual(len(self.ledger.checkpoints(self.gen)), 1)
        self.assertIsNone(self.ledger.writer)

    def test_incomplete_batch_readback_never_commits_checkpoint(self):
        f = self.fixture
        original = f.transport
        def incomplete(method, path, body):
            rows = original(method, path, body)
            if path == "/points?consistency=all" and len(rows) == 3:
                return rows[:-1]
            return rows
        f.index.transport = incomplete
        with self.assertRaisesRegex(ValueError, "MISSING_MATRIX"):
            self.run_stage(Encoder())
        self.assertEqual(self.ledger.checkpoints(self.gen), {})
        self.assertIsNotNone(self.ledger.writer)
        self.assertNotIn(f"maxsim-encoded-{self.gen}.json", self.ledger.records)

    def test_missing_plan_fails_before_claim(self):
        self.ledger.records.pop(f"maxsim-plan-{self.gen}.json")
        before = len(self.fixture.transport.calls)
        with self.assertRaisesRegex(ValueError, "CLOUD_PLAN"):
            self.run_stage(Encoder())
        self.assertIsNone(self.ledger.writer)
        self.assertEqual(len(self.fixture.transport.calls), before)

    def test_partial_prior_checkpoint_reused_in_new_generation_without_ready(self):
        from session_search.maxsim_cloud_refresh import prepare_plan_from_corpus, validate_plan
        from session_search.shard_bundle import build_bundle
        f = self.fixture
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            partial = self.run_stage(Encoder(), batches=2)
            self.assertEqual(partial["status"], "BUILDING")
            prior = self.gen
            old_plan = f.doc
            # A different accepted generation with the same prior texts plus one.
            f.ingest("three", ["400"])
            bundle = f.inputs / "next.zip"
            manifest = build_bundle(f.corpus, provider="chatgpt", shard_id="chatgpt-0001", output_path=bundle)
            pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
            pin["state"] = "READY"
            doc = prepare_plan_from_corpus(f.corpus, [pin], {"chatgpt-0001": bundle})
            plan, _, _ = validate_plan(doc, doc["plan_sha256"])
            gen = doc["generation"]
            self.assertNotEqual(gen, prior)
            self.ledger.records[f"maxsim-plan-{gen}.json"] = doc
            reader = fixtures.Reader(pin, ["100", "200", "300", "400"])
            encoder = Encoder()
            result = run_job(self.ledger, gen, doc["plan_sha256"],
                lambda pins: {"chatgpt-0001": reader}, lambda: f.index, lambda: encoder,
                previous_generation=f.previous, max_batches=4,
                reuse_checkpoint=(prior, old_plan["plan_sha256"]))
            self.assertEqual(result["status"], "STAGED_VERIFIED")
            self.assertEqual(result["distinct"], len(plan.keys))
            # The first two sorted hashes include 300 in this fixture.
            self.assertEqual(encoder.encoded, ["400"])
            self.assertEqual(len(reader.read_keys), 1)
            self.assertNotIn(f"maxsim-ready-{prior}.json", self.ledger.records)
            self.assertNotIn(f"maxsim-ready-{gen}.json", self.ledger.records)

    def test_explicit_local_source_matches_canonical_stage_without_router(self):
        f = self.fixture
        encoder = Encoder()
        def unexpected_router(_):
            self.fail("remote reader used for explicit local source")
        result = run_job(self.ledger, self.gen, f.doc["plan_sha256"],
                         unexpected_router, lambda: f.index, lambda: encoder,
                         previous_generation=f.previous, max_batches=4,
                         local_corpus=f.corpus)
        self.assertEqual(result["status"], "STAGED_VERIFIED")
        self.assertEqual(result["distinct"], 3)
        self.assertEqual(encoder.encoded, ["300"])
        self.assertIsNone(self.ledger.writer)
        self.assertNotIn(f"maxsim-ready-{self.gen}.json", self.ledger.records)
        self.assertEqual(f.readers["chatgpt-0001"].read_keys, [])
        # Independent parity with the canonical local refresh, including the
        # exact encoded manifest, rather than only equal document counts.
        from session_search.maxsim_operator import refresh
        from session_search.maxsim_manifest import _read
        local = refresh(f.corpus, f.receipts, f.index, Encoder(),
                        previous_generation=f.previous)
        self.assertEqual(local["status"], "READY")
        name = f"maxsim-encoded-{self.gen}.json"
        self.assertEqual(self.ledger.records[name], _read(f.receipts / name))

    def test_local_source_changed_after_accepted_plan_rejected_before_claim(self):
        f = self.fixture
        f.ingest("changed", ["400"])
        before = len(f.transport.calls)
        with self.assertRaisesRegex(ValueError, "LOCAL_SOURCE_PLAN"):
            run_job(self.ledger, self.gen, f.doc["plan_sha256"],
                    lambda _: self.fail("unexpected remote reader"), lambda: f.index, Encoder,
                    previous_generation=f.previous, max_batches=4, local_corpus=f.corpus)
        self.assertIsNone(self.ledger.writer)
        self.assertEqual(len(f.transport.calls), before)
        self.assertNotIn(f"maxsim-encoded-{self.gen}.json", self.ledger.records)

    def test_local_source_duplicate_occurrence_rejected_with_unchanged_keys(self):
        from session_search.semantic_generation import capture_generation

        f = self.fixture
        original = capture_generation(f.corpus)
        f.ingest("duplicate-occurrence", ["100"])
        changed = capture_generation(f.corpus)
        self.assertEqual(changed.keys, original.keys)
        self.assertNotEqual(changed.receipt(), original.receipt())
        before = len(f.transport.calls)
        with self.assertRaisesRegex(ValueError, "LOCAL_SOURCE_PLAN"):
            run_job(self.ledger, self.gen, f.doc["plan_sha256"],
                    lambda _: self.fail("unexpected remote reader"), lambda: f.index, Encoder,
                    previous_generation=f.previous, max_batches=4, local_corpus=f.corpus)
        self.assertIsNone(self.ledger.writer)
        self.assertEqual(len(f.transport.calls), before)
        self.assertNotIn(f"maxsim-encoded-{self.gen}.json", self.ledger.records)

    def test_explicit_local_source_keeps_remote_single_writer_contract(self):
        f = self.fixture
        self.ledger.writer = (self.gen, "synthetic-other-owner")
        before = len(f.transport.calls)
        with self.assertRaisesRegex(ValueError, "CLOUD_WRITER_BUSY"):
            run_job(self.ledger, self.gen, f.doc["plan_sha256"],
                    lambda _: self.fail("unexpected remote reader"), lambda: f.index, Encoder,
                    previous_generation=f.previous, max_batches=4, local_corpus=f.corpus)
        self.assertEqual(self.ledger.writer, (self.gen, "synthetic-other-owner"))
        self.assertEqual(len(f.transport.calls), before)

    def test_partial_prior_plan_digest_rejected_before_claim(self):
        f = self.fixture
        with self.assertRaisesRegex(ValueError, "CLOUD_PLAN"):
            run_job(self.ledger, self.gen, f.doc["plan_sha256"],
                    lambda pins: f.readers, lambda: f.index, Encoder,
                    previous_generation=f.previous, max_batches=1,
                    reuse_checkpoint=(self.gen, "0"*64))
        self.assertIsNone(self.ledger.writer)
