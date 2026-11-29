"""Exact replay retains integrity checks without one global scan per artifact."""
from contextlib import closing
import sqlite3
from unittest.mock import patch
import unittest

from session_search import corpus_store as c
import test_scoped_projection_reference as fixtures


class ReconciledNoopIntegrityTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ScopedReplayTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        t = self.fixture
        self.sources = t.export("a", [t.f.conversation(cid=f"family-{i}") for i in range(4)])
        self.assertEqual(len(self.sources), 8)
        self.assertEqual(c.ingest_reconciled_many(self.sources, t.corpus)["status"], "COMPLETE")

    def test_many_inputs_one_post_connect_integrity_check(self):
        t = self.fixture
        original = c._full_sqlite_integrity
        before = c.semantic_snapshot(t.corpus)
        with patch.object(c, "_full_sqlite_integrity", wraps=original) as check:
            result = c.ingest_reconciled_many(self.sources, t.corpus, report_session_delta=True)
        self.assertEqual(check.call_count, 1)
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["batch_verification"]["status"], "VERIFIED")
        self.assertEqual(result["session_delta"]["status"], "NO_NEW_ARTIFACTS")
        self.assertEqual(result["session_delta"]["baseline_verification"], "projection_integrity")
        self.assertEqual(len(result["results"]), 8)
        self.assertTrue(all(row["status"] == "ALREADY_INGESTED" for row in result["results"]))
        self.assertEqual(c.semantic_snapshot(t.corpus), before)

    def test_empty_input_requires_no_post_connect_scan(self):
        with patch.object(c, "_full_sqlite_integrity", wraps=c._full_sqlite_integrity) as check:
            result = c.ingest_reconciled_many([], self.fixture.corpus, report_session_delta=True)
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["results"], [])
        self.assertEqual(check.call_count, 0)

    def test_first_post_connect_integrity_failure_is_not_success(self):
        t = self.fixture
        before = c.semantic_snapshot(t.corpus)
        with patch.object(c, "_full_sqlite_integrity", return_value="synthetic failure") as check:
            with self.assertRaisesRegex(RuntimeError, "sqlite integrity failure"):
                c.ingest_reconciled_many(self.sources, t.corpus, report_session_delta=True)
        self.assertEqual(check.call_count, 1)
        self.assertEqual(c.semantic_snapshot(t.corpus), before)
        self.assertFalse(t.paths.mutation_lock.exists())

    def test_later_membership_error_still_rejected(self):
        t = self.fixture
        original = c._verify_existing_membership
        calls = []
        def observe(*args, **kwargs):
            calls.append(args[2].artifact_sha256)
            if len(calls) == len(self.sources):
                raise RuntimeError("synthetic later membership mismatch")
            return original(*args, **kwargs)
        with patch.object(c, "_verify_existing_membership", side_effect=observe):
            with self.assertRaisesRegex(RuntimeError, "later membership mismatch"):
                c.ingest_reconciled_many(self.sources, t.corpus)
        self.assertEqual(len(calls), len(self.sources))
        self.assertFalse(t.paths.mutation_lock.exists())

    def test_post_connect_scan_covers_legacy_schema_migration(self):
        t = self.fixture
        with closing(sqlite3.connect(t.paths.db)) as conn:
            conn.execute("ALTER TABLE messages DROP COLUMN provider_order")
            conn.commit()
        original = c._full_sqlite_integrity
        def observe(conn):
            self.assertTrue(t.paths.mutation_lock.exists())
            self.assertIn("provider_order", {row[1] for row in conn.execute("PRAGMA table_info(messages)")})
            return original(conn)
        with patch.object(c, "_full_sqlite_integrity", side_effect=observe) as check:
            result = c.ingest_reconciled_many(self.sources, t.corpus)
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(check.call_count, 1)
