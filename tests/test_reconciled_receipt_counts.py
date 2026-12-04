"""Reconciled receipts retain exact counts without repeating batch scans."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_corpus_store import _message, _write_capture

from session_search import corpus_store as store


class ReconciledReceiptCountsTest(unittest.TestCase):
    def test_mixed_refresh_reuses_verified_counts_in_every_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            corpus = root / "corpus"
            a = _write_capture(
                root / "a.zip", "session-a", [_message("a1", "alpha", 1.0)]
            )
            b = _write_capture(
                root / "b.zip",
                "session-b",
                [_message("b1", "beta", 2.0), _message("b2", "gamma", 3.0)],
            )
            c = _write_capture(
                root / "c.zip", "session-b", [_message("b2", "gamma", 3.0)]
            )
            self.assertEqual(store.ingest_artifact(a, corpus)["status"], "INGESTED")
            paths = store.CorpusPaths.from_root(corpus)
            prior_receipts = set(paths.ingest_receipts.glob("*.json"))
            with (
                mock.patch.object(
                    store,
                    "_corpus_postcondition_counts",
                    wraps=store._corpus_postcondition_counts,
                ) as counts,
                mock.patch.object(
                    store,
                    "verify_ingest_postconditions",
                    wraps=store.verify_ingest_postconditions,
                ) as custody,
            ):
                result = store.ingest_reconciled_many([a, b, c], corpus)
            self.assertEqual(result["status"], "COMPLETE")
            self.assertEqual(result["batch_verification"]["status"], "VERIFIED")
            self.assertEqual(
                [row["status"] for row in result["results"]],
                ["ALREADY_INGESTED", "INGESTED", "INGESTED"],
            )
            with sqlite3.connect(paths.db) as conn:
                expected = {
                    "sessions": conn.execute(
                        "SELECT count(*) FROM sessions"
                    ).fetchone()[0],
                    "artifacts": conn.execute(
                        "SELECT count(*) FROM artifacts"
                    ).fetchone()[0],
                    "messages": conn.execute(
                        "SELECT count(*) FROM messages"
                    ).fetchone()[0],
                    "payload_pages": conn.execute(
                        "SELECT count(*) FROM payload_pages"
                    ).fetchone()[0],
                    "message_sources": conn.execute(
                        "SELECT count(*) FROM message_sources"
                    ).fetchone()[0],
                }
            self.assertEqual(
                expected,
                {
                    "sessions": 2,
                    "artifacts": 3,
                    "messages": 3,
                    "payload_pages": 3,
                    "message_sources": 4,
                },
            )
            receipts = [
                json.loads(path.read_text())
                for path in set(paths.ingest_receipts.glob("*.json")) - prior_receipts
            ]
            self.assertCountEqual(
                [(r["artifact_sha256"], r["status"]) for r in receipts],
                [(r["artifact_sha256"], r["status"]) for r in result["results"]],
            )
            for receipt in receipts:
                self.assertEqual(
                    receipt["postconditions"],
                    {
                        "sqlite_integrity": "DEFERRED_BATCH",
                        **expected,
                    },
                )
            for row in result["results"]:
                self.assertEqual({key: row[key] for key in expected}, expected)
                self.assertNotIn("corpus_counts", row)
            self.assertEqual(custody.call_count, 3)
            self.assertEqual(counts.call_count, 0)
