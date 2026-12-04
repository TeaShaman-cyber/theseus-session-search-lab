"""Full derivation must preserve source occurrences, not only message counts."""

import hashlib
import json
import sqlite3
import sys
import tempfile
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from test_corpus_store import _fts_count, _message, _write_capture

from session_search import corpus_store as c
from session_search import neon_materializer as materializer
from session_search import shard_bundle as bundle


def source_rows(paths):
    with closing(sqlite3.connect(paths.db)) as conn:
        return set(
            conn.execute(
                "SELECT m.session_id,m.message_id,a.sha256,p.member_name,"
                "s.page_position,s.source_message_id,s.source_object_sha256 "
                "FROM message_sources s JOIN messages m ON m.row_id=s.message_row_id "
                "JOIN payload_pages p ON p.page_id=s.page_id "
                "JOIN artifacts a ON a.artifact_id=p.artifact_id"
            ).fetchall()
        )


def authority_bytes(paths):
    files = [
        *paths.accepted_ledger.glob("*.json"),
        *paths.artifacts_sha256.glob("*.zip"),
    ]
    return {p: p.read_bytes() for p in files}


class SourceOccurrenceIntegrityTest(unittest.TestCase):
    def make_corpus(self, root):
        paths = c.CorpusPaths.from_root(root / "corpus")
        expected = set()
        for filename, sid, ui in (
            ("first", "session-a", "first"),
            ("repeat", "session-a", "repeat"),
            ("other", "session-b", "first"),
        ):
            message = _message("m1", "same text", 1.0, metadata={"ui": ui})
            capture = _write_capture(root / f"{filename}.zip", sid, [message])
            self.assertEqual(
                c.ingest_artifact(capture, paths.root)["status"], "INGESTED"
            )
            sha = hashlib.sha256(capture.read_bytes()).hexdigest()
            digest = hashlib.sha256(
                json.dumps(
                    message,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            expected.add(
                (sid, "m1", sha, "optional/conversation-1.bin", 0, "m1", digest)
            )
        self.assertEqual(source_rows(paths), expected)
        self.assertEqual(len(expected), 3)
        self.assertEqual(_fts_count(paths.root, '"same"'), 2)
        self.assertEqual(c.verify_corpus(paths.root)["status"], "VERIFIED")
        return paths, expected

    def test_equal_text_keeps_distinct_session_identity_and_repeated_occurrences(self):
        with tempfile.TemporaryDirectory() as td:
            paths, expected = self.make_corpus(Path(td))
            self.assertEqual(len({(r[0], r[1]) for r in expected}), 2)
            self.assertEqual(len({r[-1] for r in expected}), 2)
            before = authority_bytes(paths)
            self.assertEqual(c.rebuild_corpus(paths.root)["status"], "REBUILT")
            self.assertEqual(source_rows(paths), expected)
            self.assertEqual(authority_bytes(paths), before)
            self.assertEqual(_fts_count(paths.root, '"same"'), 2)

    def test_full_replay_rejects_source_occurrence_drift_and_rebuild_restores_it(self):
        # Only disposable SQLite fixtures are changed. Accepted bytes and
        # message/search identity stay unchanged throughout these fault cases.
        for change in (
            "DELETE FROM message_sources WHERE page_id=1",
            "UPDATE message_sources SET page_position=5 WHERE page_id=1",
            "UPDATE message_sources SET source_object_sha256=? WHERE page_id=1",
        ):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as td:
                paths, expected = self.make_corpus(Path(td))
                authority = authority_bytes(paths)
                params = ("f" * 64,) if "?" in change else ()
                with closing(sqlite3.connect(paths.db)) as conn, conn:
                    conn.execute("PRAGMA foreign_keys=ON")
                    self.assertEqual(conn.execute(change, params).rowcount, 1)
                    self.assertEqual(
                        conn.execute("PRAGMA integrity_check").fetchone()[0], "ok"
                    )
                    self.assertEqual(
                        conn.execute("PRAGMA foreign_key_check").fetchall(), []
                    )
                self.assertNotEqual(source_rows(paths), expected)
                self.assertEqual(_fts_count(paths.root, '"same"'), 2)
                projection_before = paths.db.read_bytes()
                quick = c.verify_projection_consistency(paths.root)
                self.assertEqual(quick["status"], "PROJECTION_CONSISTENT")
                self.assertFalse(quick["derivation_verified"])
                self.assertFalse(quick["artifact_bytes_verified"])
                full = c.verify_corpus(paths.root)
                self.assertEqual(full["status"], "RECONCILIATION_REQUIRED")
                self.assertEqual(
                    full["reason"],
                    "current projection does not derive from accepted artifacts",
                )
                self.assertTrue(full["component"].startswith("sources:"))
                self.assertEqual(paths.db.read_bytes(), projection_before)
                self.assertEqual(authority_bytes(paths), authority)
                self.assertEqual(c.rebuild_corpus(paths.root)["status"], "REBUILT")
                self.assertEqual(source_rows(paths), expected)
                self.assertEqual(authority_bytes(paths), authority)
                self.assertEqual(c.verify_corpus(paths.root)["status"], "VERIFIED")
                self.assertEqual(_fts_count(paths.root, '"same"'), 2)
                self.assertFalse(paths.mutation_lock.exists())

    def test_verified_materialization_requires_derivation_not_only_generation_identity(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            paths, expected = self.make_corpus(root)
            authority = authority_bytes(paths)
            scope = {"provider": "chatgpt", "shard_id": "chatgpt-0001"}
            manifest = materializer.build_source_manifest(paths.root, **scope)
            original_bundle = root / "original.zip"
            receipt = bundle.build_bundle(
                paths.root, output_path=original_bundle, **scope
            )
            self.assertEqual(receipt["generation_id"], manifest["generation_id"])
            self.assertEqual(
                receipt["accepted_set_sha256"], manifest["accepted_set_sha256"]
            )
            self.assertEqual(receipt["message_count"], 2)
            original_bytes = original_bundle.read_bytes()

            # Source links can be incomplete even when all serving rows and
            # generation identity remain unchanged.
            with closing(sqlite3.connect(paths.db)) as conn, conn:
                conn.execute("DELETE FROM message_sources WHERE page_id=1")
            self.assertNotEqual(source_rows(paths), expected)
            self.assertEqual(
                materializer.build_source_manifest(paths.root, **scope), manifest
            )
            self.assertEqual(
                c.verify_projection_consistency(paths.root)["status"],
                "PROJECTION_CONSISTENT",
            )

            driver = types.ModuleType("psycopg2")
            driver.connect = mock.Mock(
                side_effect=AssertionError("unexpected external connection")
            )
            extras = types.ModuleType("psycopg2.extras")
            extras.execute_values = mock.Mock(
                side_effect=AssertionError("unexpected external write")
            )
            with mock.patch.dict(
                sys.modules, {"psycopg2": driver, "psycopg2.extras": extras}
            ):
                with self.assertRaisesRegex(ValueError, "^SOURCE_CORPUS_NOT_VERIFIED$"):
                    materializer.load_building_generation(
                        paths.root, database_url="synthetic", **scope
                    )
                driver.connect.assert_not_called()
                extras.execute_values.assert_not_called()

            with self.assertRaisesRegex(ValueError, "^SOURCE_CORPUS_NOT_VERIFIED$"):
                bundle.build_bundle(paths.root, output_path=original_bundle, **scope)
            self.assertEqual(original_bundle.read_bytes(), original_bytes)
            pair = root / "pair"
            with self.assertRaisesRegex(ValueError, "^SOURCE_CORPUS_NOT_VERIFIED$"):
                bundle.build_bundle_pair(paths.root, output_dir=pair, **scope)
            self.assertFalse(pair.exists())
            self.assertEqual(list(root.glob(".bundle-pair-*")), [])
            self.assertEqual(authority_bytes(paths), authority)
            self.assertFalse(paths.mutation_lock.exists())

            self.assertEqual(c.rebuild_corpus(paths.root)["status"], "REBUILT")
            self.assertEqual(source_rows(paths), expected)
            recovered = bundle.build_bundle_pair(paths.root, output_dir=pair, **scope)
            self.assertEqual(recovered["bundle"], receipt)
            for name in recovered["files"]:
                self.assertEqual(bundle.verify_bundle(pair / name), receipt)
                self.assertEqual((pair / name).read_bytes(), original_bytes)
            self.assertEqual(authority_bytes(paths), authority)
            self.assertFalse(paths.mutation_lock.exists())


if __name__ == "__main__":
    unittest.main()
