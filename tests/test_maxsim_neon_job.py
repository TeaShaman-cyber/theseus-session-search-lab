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

    def test_missing_plan_fails_before_claim(self):
        self.ledger.records.pop(f"maxsim-plan-{self.gen}.json")
        before = len(self.fixture.transport.calls)
        with self.assertRaisesRegex(ValueError, "CLOUD_PLAN"):
            self.run_stage(Encoder())
        self.assertIsNone(self.ledger.writer)
        self.assertEqual(len(self.fixture.transport.calls), before)
