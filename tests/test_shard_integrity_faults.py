"""Isolated source-integrity contracts: real SQLite faults and collaborator faults."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from session_search import shard_integrity as integrity
from session_search.corpus_store import CorpusPaths, ingest_artifact
from tests.test_corpus_store import _message, _write_capture


class ShardIntegrityFaultContracts(unittest.TestCase):
    def make_corpus(self, root):
        corpus = root / "corpus"
        for name, text in (("one", "alpha"), ("two", "текст")):
            capture = _write_capture(
                root / f"{name}.zip", name,
                [_message("m", text, 1.0)], complete=True,
            )
            self.assertEqual(ingest_artifact(capture, corpus)["status"], "INGESTED")
        return CorpusPaths.from_root(corpus)

    def verify(self, paths, provider="chatgpt"):
        return integrity.verify_shard_source_integrity(
            paths.root, provider=provider, shard_id=f"{provider}-0001"
        )

    def assert_rejection(self, paths, status, reason, *, provider="chatgpt"):
        def authority_snapshot():
            files = [paths.db, *paths.accepted_ledger.glob("*.json"),
                     *paths.artifacts_sha256.glob("*.zip")]
            return {p: p.read_bytes() for p in files}

        before = authority_snapshot()
        result = self.verify(paths, provider)
        self.assertEqual((result.get("status"), result.get("reason")), (status, reason))
        self.assertEqual(result["provider"], provider)
        self.assertNotIn("generation_id", result)
        self.assertEqual(authority_snapshot(), before)
        self.assertFalse(paths.mutation_lock.exists())
        return result

    def change(self, paths, sql):
        with closing(sqlite3.connect(paths.db)) as con, con:
            con.execute(sql)

    def test_real_projection_faults_preserve_authority_and_fail_closed(self):
        for sql, status, reason, counts in (
            ("DELETE FROM artifacts WHERE artifact_id=1", "RECONCILIATION_REQUIRED",
             "accepted ledger/projection membership disagreement",
             {"accepted_artifact_count": 2, "projection_artifact_count": 1}),
            ("UPDATE artifact_routes SET artifact_id=999 WHERE artifact_id=1",
             "RECONCILIATION_REQUIRED", "artifact route membership disagreement",
             {"route_count": 2, "missing_route_count": 1, "orphan_route_count": 1}),
            (("INSERT INTO artifact_routes SELECT 999,accepted_session_id,projected_session_id,"
             "route_state,route_reason,route_version FROM artifact_routes WHERE artifact_id=1"),
             "RECONCILIATION_REQUIRED", "artifact route membership disagreement",
             {"route_count": 3, "missing_route_count": 0, "orphan_route_count": 1}),
            ("UPDATE artifact_routes SET route_state='unknown' WHERE artifact_id=1",
             "UNSUPPORTED_ROUTE_CLOSURE", "shard contains unsupported route state",
             {"route_states": ["DIRECT", "unknown"]}),
            ("UPDATE sessions SET title='different' WHERE session_id='one'",
             "RECONCILIATION_REQUIRED", "session projection replay mismatch", {}),
        ):
            with self.subTest(reason=reason, sql=sql), tempfile.TemporaryDirectory() as td:
                paths = self.make_corpus(Path(td))
                self.assertEqual(self.verify(paths)["status"], "VERIFIED")
                self.change(paths, sql)
                result = self.assert_rejection(paths, status, reason)
                for key, value in counts.items():
                    self.assertEqual(result[key], value)

    def test_non_chatgpt_route_closure_not_supported(self):
        with tempfile.TemporaryDirectory() as td:
            paths = self.make_corpus(Path(td))
            # Deliberately inconsistent derived provenance, never an accepted source.
            self.change(paths, "UPDATE artifacts SET source_adapter='deepseek-export'")
            self.change(paths, "UPDATE artifact_routes SET route_state='UNRESOLVED'")
            result = self.assert_rejection(
                paths, "UNSUPPORTED_ROUTE_CLOSURE",
                "non-DIRECT family closure is only defined for ChatGPT",
                provider="deepseek",
            )
            self.assertEqual(result["route_states"], ["UNRESOLVED"])

    def test_allocator_disagreement_is_rejected_before_replay(self):
        select = integrity._select_shard_assignment
        for key, reason in (
            ("sessions", "allocator/session mismatch"),
            ("searchable_messages", "allocator/message mismatch"),
            ("searchable_text_bytes", "allocator/text-byte mismatch"),
        ):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as td:
                paths = self.make_corpus(Path(td))

                def inconsistent(*args, key=key, **kwargs):
                    shard, ids, adapters = select(*args, **kwargs)
                    return {**shard, key: shard[key] + 1}, ids, adapters

                with mock.patch.object(integrity, "_select_shard_assignment", side_effect=inconsistent):
                    self.assert_rejection(paths, "RECONCILIATION_REQUIRED", reason)
                self.assertEqual(self.verify(paths)["status"], "VERIFIED")

    def test_route_reader_and_family_closure_contract_faults(self):
        # The real schema constrains artifact identity; these simulate collaborator
        # regressions rather than claiming that duplicate IDs are valid SQLite rows.
        read_routes = integrity._route_rows
        for fault, reason in (
            ("empty", "shard has no routed artifacts"),
            ("duplicate", "duplicate routed artifact identity"),
            ("missing", "routed artifact missing from accepted ledger"),
        ):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as td:
                paths = self.make_corpus(Path(td))

                def inconsistent_routes(*args, fault=fault):
                    rows = read_routes(*args)
                    return [] if fault == "empty" else rows + rows[:1]

                if fault == "missing":
                    patch = mock.patch.object(
                        integrity, "_chatgpt_family_closure_shas",
                        return_value=({"f" * 64}, ()),
                    )
                else:
                    patch = mock.patch.object(integrity, "_route_rows", side_effect=inconsistent_routes)
                with patch:
                    result = self.assert_rejection(paths, "RECONCILIATION_REQUIRED", reason)
                    if fault == "missing":
                        self.assertEqual(result["missing_artifacts"], 1)
                self.assertEqual(self.verify(paths)["status"], "VERIFIED")

    def test_real_replay_database_faults_are_not_certified(self):
        populate = integrity._populate_projection_from_entries
        for fault, status, reason in (
            ("check", "FAILED_INTEGRITY", "replayed shard sqlite integrity failure"),
            ("foreign-key", "FAILED_INTEGRITY", "replayed shard foreign key failure"),
            ("subset", "RECONCILIATION_REQUIRED", "replayed session membership mismatch"),
        ):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as td:
                paths = self.make_corpus(Path(td))
                candidates = []

                def faulty_replay(source, target, entries, *, candidates=candidates, fault=fault):
                    candidates.append(target)
                    if fault == "subset":
                        entries = dict(list(entries.items())[:1])
                    result = populate(source, target, entries)
                    with closing(sqlite3.connect(target)) as con, con:
                        if fault == "check":
                            con.execute("CREATE TABLE synthetic_check (value INT CHECK(value > 0))")
                            con.execute("PRAGMA ignore_check_constraints=ON")
                            con.execute("INSERT INTO synthetic_check VALUES (-1)")
                        elif fault == "foreign-key":
                            con.execute("UPDATE payload_pages SET artifact_id=999 WHERE page_id=1")
                    return result

                with mock.patch.object(integrity, "_populate_projection_from_entries", side_effect=faulty_replay):
                    result = self.assert_rejection(paths, status, reason)
                    if fault == "check":
                        self.assertIn("CHECK constraint failed", result["sqlite_integrity"])
                    elif fault == "foreign-key":
                        self.assertEqual(result["foreign_key_rows"], 1)
                self.assertEqual(len(candidates), 1)
                self.assertFalse(candidates[0].parent.exists())
                self.assertEqual(self.verify(paths)["status"], "VERIFIED")

    def test_inconsistent_manifest_identity_is_rejected(self):
        manifest = integrity._manifest_from_snapshot
        with tempfile.TemporaryDirectory() as td:
            paths = self.make_corpus(Path(td))
            expected = self.verify(paths)
            calls = 0

            def inconsistent(*args, **kwargs):
                nonlocal calls
                calls += 1
                result = manifest(*args, **kwargs)
                if calls == 2:
                    result["source_manifest_sha256"] = "0" * 64
                return result

            with mock.patch.object(integrity, "_manifest_from_snapshot", side_effect=inconsistent):
                self.assert_rejection(paths, "RECONCILIATION_REQUIRED", "source manifest replay mismatch")
            self.assertEqual(self.verify(paths), expected)

    def test_selected_blob_corruption_fails_replay_without_repair(self):
        with tempfile.TemporaryDirectory() as td:
            paths = self.make_corpus(Path(td))
            clean = self.verify(paths)
            self.assertEqual(clean["status"], "VERIFIED")
            self.assertEqual(clean["session_count"], 2)
            self.assertEqual(clean["message_count"], 2)
            self.assertEqual(clean["searchable_text_bytes"], 15)
            blob = sorted(paths.artifacts_sha256.glob("*.zip"))[0]
            original = blob.read_bytes()
            blob.write_bytes(b"synthetic damaged archive")
            result = self.assert_rejection(
                paths, "FAILED_INTEGRITY", "selected accepted artifact replay failed"
            )
            self.assertEqual(result["shard_artifact_count"], 2)
            blob.write_bytes(original)
            self.assertEqual(self.verify(paths), clean)
