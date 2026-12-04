"""Single-ingest recovery when SQLite commit acknowledgement fails."""

import hashlib
import pathlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest import mock

from test_corpus_store import _counts, _fts_count, _message, _write_capture

from session_search import corpus_store as c


class CommitFaultConnection(sqlite3.Connection):
    """Use real SQLite state and raise on either side of the commit boundary."""

    fail_after_commit = False

    def commit(self):
        if self.fail_after_commit:
            super().commit()
        raise sqlite3.OperationalError("synthetic commit acknowledgement failure")


class SingleIngestRecoveryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = pathlib.Path(temp.name)
        self.corpus = root / "corpus"
        self.paths = c.CorpusPaths.from_root(self.corpus)
        self.first = _write_capture(
            root / "first.zip",
            "session-a",
            [_message("m1", "alpha", 1.0)],
        )
        self.second = _write_capture(
            root / "second.zip",
            "session-b",
            [_message("m2", "beta", 2.0)],
        )
        self.first_sha = hashlib.sha256(self.first.read_bytes()).hexdigest()
        self.second_sha = hashlib.sha256(self.second.read_bytes()).hexdigest()
        c.ingest_artifact(self.first, self.corpus)
        self.first_entry = c.accepted_entry_path(
            self.paths, self.first_sha
        ).read_bytes()
        self.receipts = {
            p.name: p.read_bytes() for p in self.paths.ingest_receipts.glob("*.json")
        }
        self.before_counts = _counts(self.corpus)

    def fail_commit(self, *, after_commit):
        with closing(
            sqlite3.connect(self.paths.db, factory=CommitFaultConnection)
        ) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.fail_after_commit = after_commit
            with (
                mock.patch.object(c, "_connect_corpus", return_value=conn),
                self.assertRaisesRegex(
                    RuntimeError,
                    "^RECONCILIATION_REQUIRED: ledger accepted but projection commit failed$",
                ) as caught,
            ):
                c.ingest_artifact(self.second, self.corpus)
            self.assertIsInstance(caught.exception.__cause__, sqlite3.OperationalError)
        ledger = c.read_accepted_ledger(self.paths)
        self.assertEqual(set(ledger), {self.first_sha, self.second_sha})
        self.assertEqual(
            c.accepted_entry_path(self.paths, self.first_sha).read_bytes(),
            self.first_entry,
        )
        self.assertEqual(ledger[self.second_sha]["session_id"], "session-b")
        blob = self.paths.artifacts_sha256 / (self.second_sha + ".zip")
        self.assertEqual(blob.read_bytes(), self.second.read_bytes())
        self.assertEqual(
            {p.name: p.read_bytes() for p in self.paths.ingest_receipts.glob("*.json")},
            self.receipts,
        )
        self.assertFalse(self.paths.mutation_lock.exists())
        self.assertEqual(list(self.paths.staging.iterdir()), [])

    def assert_recovered_messages(self):
        self.assertEqual(c.verify_corpus(self.corpus)["status"], "VERIFIED")
        with closing(sqlite3.connect(self.paths.db)) as conn:
            rows = conn.execute(
                "SELECT m.session_id,m.message_id,m.text,a.sha256 "
                "FROM messages m JOIN message_sources s ON s.message_row_id=m.row_id "
                "JOIN payload_pages p ON p.page_id=s.page_id "
                "JOIN artifacts a ON a.artifact_id=p.artifact_id ORDER BY m.session_id"
            ).fetchall()
        self.assertEqual(
            rows,
            [
                ("session-a", "m1", "alpha", self.first_sha),
                ("session-b", "m2", "beta", self.second_sha),
            ],
        )
        self.assertEqual(_fts_count(self.corpus, "alpha"), 1)
        self.assertEqual(_fts_count(self.corpus, "beta"), 1)
        before = _counts(self.corpus)
        ledger = {
            p.name: p.read_bytes() for p in self.paths.accepted_ledger.glob("*.json")
        }
        result = c.ingest_artifact(self.second, self.corpus)
        self.assertEqual(
            (result["status"], result["mutation"]), ("ALREADY_INGESTED", "none")
        )
        self.assertEqual(_counts(self.corpus), before)
        self.assertEqual(
            {p.name: p.read_bytes() for p in self.paths.accepted_ledger.glob("*.json")},
            ledger,
        )
        self.assertFalse(self.paths.mutation_lock.exists())

    def test_failed_commit_requires_rebuild_from_accepted_ledger(self):
        self.fail_commit(after_commit=False)
        self.assertEqual(_counts(self.corpus), self.before_counts)
        self.assertEqual(
            c.verify_corpus(self.corpus)["status"], "RECONCILIATION_REQUIRED"
        )
        with self.assertRaisesRegex(
            RuntimeError, "ledger/projection membership disagreement"
        ):
            c.ingest_artifact(self.second, self.corpus)
        ledger = {
            p.name: p.read_bytes() for p in self.paths.accepted_ledger.glob("*.json")
        }
        self.assertEqual(c.rebuild_corpus(self.corpus)["status"], "REBUILT")
        self.assertEqual(
            {p.name: p.read_bytes() for p in self.paths.accepted_ledger.glob("*.json")},
            ledger,
        )
        self.assert_recovered_messages()

    def test_lost_commit_acknowledgement_is_verified_without_rebuild(self):
        self.fail_commit(after_commit=True)
        self.assert_recovered_messages()


if __name__ == "__main__":
    unittest.main()
