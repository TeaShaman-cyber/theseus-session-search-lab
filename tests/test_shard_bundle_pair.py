"""Two independent serializations under one full source audit."""
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from session_search import neon_materializer as materializer
from session_search import shard_bundle as bundle
from session_search.chatgpt_export import ingest_export
from session_search.corpus_store import CorpusMutationLock, CorpusPaths
import test_chatgpt_export as fixtures


class BundlePairTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.corpus = self.root / "corpus"
        f = fixtures.ChatGPTExportAdapterTest()
        source = f.write_export(self.root, [f.conversation(cid="family-a"), f.conversation(cid="family-b")])
        self.assertEqual(ingest_export(source, self.corpus)["status"], "COMPLETE")
        self.target = self.root / "pair"
        self.kwargs = dict(provider="chatgpt", shard_id="chatgpt-0001")

    def test_one_audit_two_independent_captures_and_legacy_bytes(self):
        legacy = self.root / "legacy.zip"
        expected = bundle.build_bundle(self.corpus, **self.kwargs, output_path=legacy)
        original = materializer._load_rows_for_sessions
        def locked_capture(*args):
            with self.assertRaisesRegex(RuntimeError, "CORPUS_MUTATION_LOCKED"):
                with CorpusMutationLock(CorpusPaths.from_root(self.corpus), "test"):
                    self.fail("concurrent cooperating writer entered")
            return original(*args)
        with patch.object(materializer, "verify_corpus", wraps=materializer.verify_corpus) as audit, patch.object(materializer, "_load_rows_for_sessions", side_effect=locked_capture) as capture:
            result = bundle.build_bundle_pair(self.corpus, **self.kwargs, output_dir=self.target)
        self.assertEqual(audit.call_count, 1)
        self.assertEqual(capture.call_count, 2)
        self.assertEqual(result["bundle"], expected)
        self.assertEqual(result["verification_mode"], "FULL_CORPUS_ONCE_LOCKED_PAIR_V1")
        for name in ("a.zip", "b.zip"):
            self.assertEqual(bundle.verify_bundle(self.target / name), expected)
            self.assertEqual((self.target / name).read_bytes(), legacy.read_bytes())
        self.assertFalse(CorpusPaths.from_root(self.corpus).mutation_lock.exists())

    def test_corrupted_blob_fails_before_output(self):
        path = next(p for p in CorpusPaths.from_root(self.corpus).artifacts_sha256.rglob("*") if p.is_file())
        path.write_bytes(b"corrupted synthetic blob")
        with self.assertRaisesRegex(ValueError, "SOURCE_CORPUS_NOT_VERIFIED"):
            bundle.build_bundle_pair(self.corpus, **self.kwargs, output_dir=self.target)
        self.assertFalse(self.target.exists())
        self.assertFalse(CorpusPaths.from_root(self.corpus).mutation_lock.exists())

    def test_second_serialization_failure_does_not_publish_pair(self):
        writer = bundle._write_snapshot_bundle
        calls = []
        def fail_second(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("synthetic disk failure")
            return writer(*args, **kwargs)
        with patch.object(bundle, "_write_snapshot_bundle", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "synthetic disk failure"):
                bundle.build_bundle_pair(self.corpus, **self.kwargs, output_dir=self.target)
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.root.glob(".bundle-pair-*")), [])
        self.assertFalse(CorpusPaths.from_root(self.corpus).mutation_lock.exists())

    def test_existing_destination_is_not_replaced(self):
        self.target.mkdir()
        sentinel = self.target / "keep"
        sentinel.write_text("keep")
        with self.assertRaisesRegex(ValueError, "BUNDLE_PAIR_DESTINATION_EXISTS"):
            bundle.build_bundle_pair(self.corpus, **self.kwargs, output_dir=self.target)
        self.assertEqual(sentinel.read_text(), "keep")

    def test_second_output_readback_detects_corruption(self):
        writer = bundle._write_snapshot_bundle
        def tamper_second(path, *args):
            receipt = writer(path, *args)
            if path.name == "b.zip":
                with path.open("ab") as stream:
                    stream.write(b"unexpected suffix")
            return receipt
        with patch.object(bundle, "_write_snapshot_bundle", side_effect=tamper_second):
            with self.assertRaisesRegex(ValueError, "BUNDLE_PAIR_READBACK_MISMATCH"):
                bundle.build_bundle_pair(self.corpus, **self.kwargs, output_dir=self.target)
        self.assertFalse(self.target.exists())
        self.assertFalse(CorpusPaths.from_root(self.corpus).mutation_lock.exists())

    def test_cli_emits_verified_pair_summary(self):
        result = subprocess.run(
            [sys.executable, "scripts/shard_bundle.py", "build-pair",
             "--corpus", str(self.corpus), "--provider", "chatgpt",
             "--shard-id", "chatgpt-0001", "--output-dir", str(self.target)],
            capture_output=True, text=True, check=True,
        )
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["files"], ["a.zip", "b.zip"])
        self.assertEqual(receipt["bundle"], bundle.verify_bundle(self.target / "a.zip"))
        self.assertEqual(receipt["bundle"], bundle.verify_bundle(self.target / "b.zip"))

    def test_full_audit_rejects_corruption_outside_selected_shard(self):
        from test_verified_bundle_handoff_reference import fixture_allocation
        paths = CorpusPaths.from_root(self.corpus)
        with patch.object(materializer, "allocate_sessions", fixture_allocation):
            with sqlite3.connect(paths.db) as con:
                _, ids, _ = materializer._select_shard_assignment(con, **self.kwargs)
                marks = ",".join("?" for _ in ids)
                sha = con.execute(
                    "SELECT a.sha256 FROM artifacts a JOIN artifact_routes r USING(artifact_id) "
                    f"WHERE r.projected_session_id NOT IN ({marks}) LIMIT 1", ids,
                ).fetchone()[0]
            (paths.artifacts_sha256 / f"{sha}.zip").write_bytes(b"corrupt outside shard")
            with self.assertRaisesRegex(ValueError, "SOURCE_CORPUS_NOT_VERIFIED"):
                bundle.build_bundle_pair(self.corpus, **self.kwargs, output_dir=self.target)
        self.assertFalse(self.target.exists())

    def test_valid_but_different_second_snapshot_is_rejected(self):
        capture = bundle._capture_locked_snapshot
        calls = []
        def differing(*args, **kwargs):
            manifest, sessions, messages, provenance = capture(*args, **kwargs)
            calls.append(1)
            if len(calls) == 2:
                messages[0] = (*messages[0][:-1], "different synthetic text")
                manifest = materializer._manifest_from_snapshot(
                    materializer.load_accepted_ledger(self.corpus), sessions, messages,
                    manifest["source_adapters"], **self.kwargs,
                )
            return manifest, sessions, messages, provenance
        with patch.object(bundle, "_capture_locked_snapshot", side_effect=differing):
            with self.assertRaisesRegex(ValueError, "BUNDLE_PAIR_NONDETERMINISTIC"):
                bundle.build_bundle_pair(self.corpus, **self.kwargs, output_dir=self.target)
        self.assertFalse(self.target.exists())

    def test_busy_lock_fails_closed(self):
        paths = CorpusPaths.from_root(self.corpus)
        with CorpusMutationLock(paths, "existing-writer"):
            with self.assertRaisesRegex(RuntimeError, "CORPUS_MUTATION_LOCKED"):
                bundle.build_bundle_pair(self.corpus, **self.kwargs, output_dir=self.target)
            self.assertTrue(paths.mutation_lock.exists())
            self.assertFalse(self.target.exists())
