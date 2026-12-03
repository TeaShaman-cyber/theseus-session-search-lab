"""Synthetic batch ingest contracts at the accepted-ledger publication boundary."""
import hashlib
import pathlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest import mock

from session_search import corpus_store as c
from session_search.artifact import normalize_artifact
from test_corpus_store import _message, _write_capture


def artifact(root, name, session, messages):
    return _write_capture(root / (name + ".zip"), session, messages, complete=True)


def message(mid, text, time):
    return _message(mid, text, time, role="user")


def digest(shas):
    return hashlib.sha256("".join(sha + "\n" for sha in sorted(shas)).encode("ascii")).hexdigest()


class ReconciledBatchContract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)
        self.corpus = self.root / "corpus"
        self.paths = c.CorpusPaths.from_root(self.corpus)
        self.a = artifact(self.root, "a", "one", [message("m1", "alpha", 1.0)])
        self.b = artifact(self.root, "b", "two", [message("m2", "текст", 2.0)])
        self.a2 = artifact(self.root, "a2", "one", [
            message("m1", "alpha", 1.0), message("m3", "next", 3.0),
        ])
        self.shas = {p: normalize_artifact(p).artifact_sha256 for p in (self.a, self.b, self.a2)}

    def ingest(self, sources, *, delta=True):
        return c.ingest_reconciled_many(sources, self.corpus, report_session_delta=delta)

    def publication_snapshot(self):
        files = [self.paths.db, *self.paths.accepted_ledger.glob("*.json"),
                 *self.paths.ingest_receipts.glob("*.json")]
        return {p.relative_to(self.corpus): p.read_bytes() for p in files if p.exists()}

    def assert_clean_staging(self):
        self.assertFalse(self.paths.mutation_lock.exists())
        self.assertEqual(list(self.paths.staging.iterdir()), [])

    def test_batch_delta_membership_order_and_idempotence(self):
        first = self.ingest([self.a])
        delta = first["session_delta"]
        self.assertEqual(delta["status"], "BOOTSTRAP")
        self.assertEqual(delta["baseline_verification"], "empty_uninitialized_corpus")
        self.assertIsNone(delta["previous_accepted_set_sha256"])
        self.assertEqual(delta["current_accepted_set_sha256"], digest({self.shas[self.a]}))
        self.assertEqual((delta["added"], delta["changed"], delta["removed"]), (["one"], [], []))
        second = self.ingest([self.b, self.a, self.a2])
        self.assertEqual([r["status"] for r in second["results"]],
                         ["INGESTED", "ALREADY_INGESTED", "INGESTED"])
        self.assertEqual([r["artifact_sha256"] for r in second["results"]],
                         [self.shas[p] for p in (self.b, self.a, self.a2)])
        delta = second["session_delta"]
        self.assertEqual(delta["status"], "OBSERVED")
        self.assertEqual(delta["previous_accepted_set_sha256"], digest({self.shas[self.a]}))
        self.assertEqual(delta["current_accepted_set_sha256"], digest(set(self.shas.values())))
        self.assertEqual((delta["added"], delta["changed"], delta["removed"]), (["two"], ["one"], []))
        before = self.publication_snapshot()
        replay = self.ingest([self.a2, self.b, self.a])
        self.assertEqual(replay["session_delta"]["status"], "NO_NEW_ARTIFACTS")
        self.assertEqual([r["artifact_sha256"] for r in replay["results"]],
                         [self.shas[p] for p in (self.a2, self.b, self.a)])
        self.assertTrue(all(r["status"] == "ALREADY_INGESTED" and r["mutation"] == "none"
                            for r in replay["results"]))
        self.assertEqual(self.publication_snapshot(), before)
        self.assertNotIn("session_delta", self.ingest([], delta=False))
        self.assertEqual(c.verify_corpus(self.corpus)["status"], "VERIFIED")
        self.assert_clean_staging()

    def test_duplicate_batch_rejected_before_publication(self):
        self.ingest([self.a])
        before = self.publication_snapshot()
        with self.assertRaisesRegex(RuntimeError, "^FAILED_DUPLICATE_INGEST_SOURCE$"):
            self.ingest([self.b, self.b])
        self.assertEqual(self.publication_snapshot(), before)
        # Custody may retain copied content; it is not acceptance.
        blob = self.paths.artifacts_sha256 / (self.shas[self.b] + ".zip")
        self.assertEqual(blob.read_bytes(), self.b.read_bytes())
        self.assert_clean_staging()
        self.assertEqual(self.ingest([self.b])["results"][0]["status"], "INGESTED")

    def test_membership_gate_precedes_copying_new_sources(self):
        self.ingest([self.a])
        self.paths.db.unlink()
        before = self.publication_snapshot()
        with self.assertRaisesRegex(RuntimeError, "ledger/projection membership disagreement$"):
            self.ingest([self.b])
        self.assertEqual(self.publication_snapshot(), before)
        self.assertFalse((self.paths.artifacts_sha256 / (self.shas[self.b] + ".zip")).exists())
        self.assert_clean_staging()

    def test_unreadable_registry_is_reported_without_new_acceptance(self):
        self.paths.ensure_layout()
        with closing(sqlite3.connect(self.paths.db)):
            pass
        before = self.publication_snapshot()
        with self.assertRaisesRegex(RuntimeError, "projection artifact registry unreadable") as error:
            self.ingest([self.b])
        self.assertIsInstance(error.exception.__cause__, sqlite3.Error)
        self.assertEqual(self.publication_snapshot(), before)
        self.assertEqual(list(self.paths.artifacts_sha256.iterdir()), [])
        self.assert_clean_staging()

    def test_second_ledger_write_failure_rolls_back_whole_batch(self):
        self.ingest([self.a])
        before = self.publication_snapshot()
        real_write = c.write_accepted_entry
        writes = []
        def write_then_fail(paths, entry):
            target = real_write(paths, entry)
            writes.append(entry["artifact_sha256"])
            if len(writes) == 2:
                raise RuntimeError("synthetic second write failure")
            return target
        with mock.patch.object(c, "write_accepted_entry", side_effect=write_then_fail):
            with self.assertRaisesRegex(RuntimeError, "reconciled ingest publication failed$") as error:
                self.ingest([self.a2, self.b])
        self.assertEqual(str(error.exception.__cause__), "synthetic second write failure")
        self.assertEqual(writes, sorted([self.shas[self.a2], self.shas[self.b]]))
        self.assertEqual(self.publication_snapshot(), before)
        self.assert_clean_staging()
        self.assertEqual(c.verify_corpus(self.corpus)["status"], "VERIFIED")
        self.assertEqual(self.ingest([self.a2, self.b])["status"], "COMPLETE")

    def test_candidate_rejection_leaves_prior_publication_unchanged(self):
        self.ingest([self.a])
        before = self.publication_snapshot()
        original = c._verify_projection
        def reject_candidate(paths, target, **kwargs):
            if target != paths.db:
                return {"status": "FAILED_INTEGRITY", "reason": "synthetic candidate failure"}
            return original(paths, target, **kwargs)
        with mock.patch.object(c, "_verify_projection", side_effect=reject_candidate):
            with self.assertRaisesRegex(RuntimeError, "reconciled ingest publication failed$") as error:
                self.ingest([self.b])
        self.assertIn("candidate verification failed", str(error.exception.__cause__))
        self.assertEqual(self.publication_snapshot(), before)
        self.assert_clean_staging()
        self.assertEqual(c.verify_corpus(self.corpus)["status"], "VERIFIED")

    def test_postcondition_failure_does_not_claim_success_or_undo_publication(self):
        self.ingest([self.a])
        receipts = set(self.paths.ingest_receipts.glob("*.json"))
        with mock.patch.object(c, "verify_corpus", return_value={"status": "FAILED_INTEGRITY"}):
            with self.assertRaisesRegex(RuntimeError, "reconciled ingest postcondition failed"):
                self.ingest([self.b])
        self.assertEqual(set(c.read_accepted_ledger(self.paths)), {self.shas[self.a], self.shas[self.b]})
        self.assertEqual(set(self.paths.ingest_receipts.glob("*.json")), receipts)
        self.assert_clean_staging()
        self.assertEqual(c.verify_corpus(self.corpus)["status"], "VERIFIED")
        self.assertEqual(self.ingest([self.b])["results"][0]["status"], "ALREADY_INGESTED")

    def test_ledger_readback_and_prewrite_failures_preserve_previous_acceptance(self):
        self.ingest([self.a])
        before = self.publication_snapshot()
        real_write = c.write_accepted_entry
        for failure in ("before-write", "readback"):
            with self.subTest(failure=failure):
                writes = []
                def faulty_write(paths, entry, *, writes=writes, failure=failure):
                    writes.append(entry["artifact_sha256"])
                    if failure == "before-write" and len(writes) == 2:
                        raise RuntimeError("synthetic prewrite failure")
                    target = real_write(paths, entry)
                    if failure == "readback" and len(writes) == 2:
                        target.write_text("{}")
                    return target
                with mock.patch.object(c, "write_accepted_entry", side_effect=faulty_write):
                    with self.assertRaisesRegex(RuntimeError, "publication failed$") as error:
                        self.ingest([self.a2, self.b])
                expected = ("synthetic prewrite failure" if failure == "before-write"
                            else "ACCEPTED_LEDGER_READBACK_MISMATCH")
                self.assertEqual(str(error.exception.__cause__), expected)
                self.assertEqual(self.publication_snapshot(), before)
                self.assert_clean_staging()
                self.assertEqual(c.verify_corpus(self.corpus)["status"], "VERIFIED")

    def test_noop_rejects_missing_membership_after_connect(self):
        self.ingest([self.a])
        before = self.publication_snapshot()
        # Simulate a bad post-connect view without mutating the accepted projection.
        with closing(sqlite3.connect(self.paths.db)) as original:
            inconsistent = sqlite3.connect(":memory:")
            inconsistent.row_factory = sqlite3.Row
            original.backup(inconsistent)
        inconsistent.execute("DELETE FROM artifacts")
        with mock.patch.object(c, "_connect_corpus", return_value=inconsistent):
            with self.assertRaisesRegex(RuntimeError, "existing reconciled membership missing$"):
                self.ingest([self.a])
        with self.assertRaises(sqlite3.ProgrammingError):
            inconsistent.execute("SELECT 1")
        self.assertEqual(self.publication_snapshot(), before)
        self.assert_clean_staging()
