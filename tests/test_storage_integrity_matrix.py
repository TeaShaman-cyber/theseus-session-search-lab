"""Shared fault matrix for derived SQLite projections; accepted data stays intact."""
import pathlib
import sqlite3
import tempfile
import unittest
from contextlib import closing

from session_search.artifact import normalize_artifact
from session_search.corpus_store import (
    CorpusPaths, ingest_artifact, read_accepted_ledger, rebuild_corpus,
    semantic_snapshot, verify_corpus, verify_projection_consistency,
)
from session_search.shard_integrity import verify_shard_source_integrity
from test_corpus_store import _message, _write_capture


FAULTS = (
    ("DELETE FROM corpus_meta WHERE key='schema_version'", "projection schema mismatch"),
    ("DROP TABLE artifact_routes", "artifact routing projection missing"),
    ("DELETE FROM artifact_routes WHERE artifact_id=1", "artifact route missing"),
    ("UPDATE artifact_routes SET accepted_session_id='other' WHERE artifact_id=1",
     "artifact route source identity mismatch"),
    ("UPDATE artifact_routes SET route_version='unknown' WHERE artifact_id=1",
     "artifact route version mismatch"),
    ("UPDATE artifact_routes SET route_state='unknown' WHERE artifact_id=1",
     "artifact route state invalid"),
    ("UPDATE artifact_routes SET projected_session_id='missing' WHERE artifact_id=1",
     "artifact projected session missing"),
    ("UPDATE payload_pages SET session_id='session-b' WHERE artifact_id=1",
     "artifact page route mismatch"),
    ("UPDATE artifacts SET ledger_sha256='wrong' WHERE artifact_id=1", "ledger digest mismatch"),
    ("UPDATE artifacts SET size_bytes=size_bytes+1 WHERE artifact_id=1", "artifact size metadata mismatch"),
    ("UPDATE artifacts SET accepted_at='wrong' WHERE artifact_id=1", "accepted timestamp mismatch"),
)


class StorageIntegrityMatrix(unittest.TestCase):
    def make_corpus(self, root):
        corpus = root / "corpus"
        captures = [
            _write_capture(root / f"{suffix}.zip", f"session-{suffix}",
                           [_message("shared-id", f"message {suffix}", 1.0)], complete=True)
            for suffix in ("a", "b")
        ]
        for capture in captures:
            self.assertEqual(ingest_artifact(capture, corpus)["status"], "INGESTED")
        return corpus, captures[0]

    def authority_bytes(self, paths):
        return {p.relative_to(paths.root): p.read_bytes()
                for folder in (paths.accepted_ledger, paths.artifacts_sha256)
                for p in folder.iterdir() if p.is_file()}

    def change(self, paths, sql):
        with closing(sqlite3.connect(paths.db)) as conn, conn:
            conn.execute(sql)

    def test_shared_projection_faults_and_rebuild(self):
        for sql, reason in FAULTS:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as td:
                corpus, _ = self.make_corpus(pathlib.Path(td))
                paths = CorpusPaths.from_root(corpus)
                authority = self.authority_bytes(paths)
                before = semantic_snapshot(corpus)
                self.change(paths, sql)
                for verifier in (verify_projection_consistency, verify_corpus):
                    result = verifier(corpus)
                    self.assertEqual(result["status"], "RECONCILIATION_REQUIRED", result)
                    self.assertEqual(result["reason"], reason)
                self.assertEqual(self.authority_bytes(paths), authority)
                self.assertEqual(rebuild_corpus(corpus)["status"], "REBUILT")
                self.assertEqual(verify_corpus(corpus)["status"], "VERIFIED")
                self.assertEqual(semantic_snapshot(corpus), before)
                self.assertEqual(self.authority_bytes(paths), authority)

    def test_repeated_ingest_rejects_corrupted_projection_metadata(self):
        for sql, reason in (
            ("UPDATE artifacts SET size_bytes=size_bytes+1 WHERE artifact_id=1", "projection metadata mismatch"),
            ("UPDATE artifacts SET ledger_sha256='wrong' WHERE artifact_id=1", "projection ledger digest mismatch"),
        ):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as td:
                corpus, source = self.make_corpus(pathlib.Path(td))
                paths = CorpusPaths.from_root(corpus)
                authority = self.authority_bytes(paths)
                self.change(paths, sql)
                with self.assertRaisesRegex(RuntimeError, reason + "$"):
                    ingest_artifact(source, corpus)
                self.assertEqual(self.authority_bytes(paths), authority)
                self.assertEqual(rebuild_corpus(corpus)["status"], "REBUILT")
                self.assertEqual(ingest_artifact(source, corpus)["status"], "ALREADY_INGESTED")

    def test_verification_levels_distinguish_missing_blob_from_projection_drift(self):
        with tempfile.TemporaryDirectory() as td:
            corpus, source = self.make_corpus(pathlib.Path(td))
            paths = CorpusPaths.from_root(corpus)
            blob = paths.artifacts_sha256 / (normalize_artifact(source).artifact_sha256 + ".zip")
            original = blob.read_bytes()
            blob.unlink()
            self.assertEqual(verify_projection_consistency(corpus)["status"], "PROJECTION_CONSISTENT")
            full = verify_corpus(corpus)
            self.assertEqual((full["status"], full["reason"]),
                             ("FAILED_INTEGRITY", "accepted artifact missing"))
            shard = verify_shard_source_integrity(corpus, provider="chatgpt", shard_id="chatgpt-0001")
            self.assertEqual((shard["status"], shard["reason"]),
                             ("FAILED_INTEGRITY", "selected accepted artifact replay failed"))
            self.assertFalse(blob.exists())
            blob.write_bytes(original)
            self.assertEqual(verify_corpus(corpus)["status"], "VERIFIED")

    def test_missing_projection_distinguishes_uninitialized_and_accepted(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            empty = root / "empty"
            for verifier in (verify_projection_consistency, verify_corpus):
                result = verifier(empty)
                self.assertEqual((result["status"], result["reason"]),
                                 ("RECONCILIATION_REQUIRED", "corpus projection not initialized"))
            corpus, _ = self.make_corpus(root)
            paths = CorpusPaths.from_root(corpus)
            self.assertEqual(len(read_accepted_ledger(paths)), 2)
            paths.db.unlink()
            for verifier in (verify_projection_consistency, verify_corpus):
                result = verifier(corpus)
                self.assertEqual((result["status"], result["reason"]),
                                 ("RECONCILIATION_REQUIRED", "projection missing"))
            self.assertEqual(rebuild_corpus(corpus)["status"], "REBUILT")
