"""Synthetic boundary tests; no live PostgreSQL connection or corpus."""
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from session_search import neon_materializer as m
import test_neon_materializer as fixtures


class SourceProviderMatrix(unittest.TestCase):
    def test_unsharded_source_adapters(self):
        cases = [
            ([], "xai", "SOURCE_ARTIFACTS_EMPTY"),
            (["unknown"], "xai", "SOURCE_PROVIDER_UNRESOLVED:unknown"),
            (["xai-export", "unknown"], "xai", "SOURCE_PROVIDER_UNRESOLVED:unknown"),
            (["deepseek-export"], "xai", "SOURCE_PROVIDER_MISMATCH"),
            (["xai-export", "deepseek-export"], "xai", "SOURCE_PROVIDER_MISMATCH"),
            (["chatgpt-export", "speed-booster-export"], "chatgpt", None),
            (["xai-export", "xai-export"], "xai", None),
        ]
        for adapters, provider, error in cases:
            with self.subTest(adapters=adapters), tempfile.TemporaryDirectory() as td:
                root = fixtures.NeonMaterializerSourceTest().make_corpus(Path(td))
                with sqlite3.connect(root / "corpus.sqlite3") as con:
                    if adapters:
                        con.executemany("UPDATE artifacts SET source_adapter=? WHERE artifact_id=?", [(a, i+1) for i,a in enumerate(adapters)])
                        if len(adapters) == 1:
                            con.execute("UPDATE artifacts SET source_adapter=?", (adapters[0],))
                    else:
                        con.execute("DELETE FROM artifacts")
                if error:
                    with self.assertRaisesRegex(ValueError, "^" + error + "$"):
                        m.load_source_rows(root, provider=provider)
                else:
                    sessions, messages = m.load_source_rows(root, provider=provider)
                    self.assertEqual(len(sessions), 2)
                    self.assertEqual([row[2] for row in messages], ["m1", "fallback-2"])


class LoaderTransactionMatrix(unittest.TestCase):
    def test_invalid_bounds_precede_source_capture(self):
        for url, batch, error in [
            ("", 0, "DATABASE_URL_MISSING"),
            ("synthetic", 0, "BATCH_SIZE_OUT_OF_BOUNDS"),
            ("synthetic", 5001, "BATCH_SIZE_OUT_OF_BOUNDS"),
        ]:
            with self.subTest(batch=batch), patch.object(m, "_capture_source_snapshot") as capture:
                with self.assertRaisesRegex(ValueError, "^" + error + "$"):
                    m.load_building_generation(Path("unused"), provider="xai", shard_id="xai-0001", database_url=url, batch_size=batch)
                capture.assert_not_called()

    def test_transaction_counts_batches_and_failure_exit(self):
        manifest = {"generation_id": "a"*64, "source_manifest_sha256": "b"*64, "session_count": 1, "message_count": 3}
        sessions = [("s", "synthetic", "PARTIAL_SESSION_SLICE", 0, 2)]
        messages = [("s", i, f"m{i}", "user", "dialogue", i, "synthetic") for i in range(3)]
        cases = [
            (("BUILDING", 1, 3), None),
            (("READY", 1, 3), "TARGET_GENERATION_NOT_BUILDING"),
            (("BUILDING", 0, 3), "TARGET_SESSION_COUNT_MISMATCH"),
            (("BUILDING", 1, 2), "TARGET_MESSAGE_COUNT_MISMATCH"),
            (("READY", 0, 2), "TARGET_GENERATION_NOT_BUILDING"),
            (("BUILDING", 0, 2), "TARGET_SESSION_COUNT_MISMATCH"),
        ]
        for row, error in cases:
            for batch in (1, 2, 5000):
                with self.subTest(row=row, batch=batch):
                    conn, cur = MagicMock(), MagicMock()
                    conn.__enter__.return_value = conn
                    conn.__exit__.return_value = False
                    conn.cursor.return_value.__enter__.return_value = cur
                    cur.fetchone.return_value = row
                    driver = types.ModuleType("psycopg2")
                    driver.connect = MagicMock(return_value=conn)
                    extras = types.ModuleType("psycopg2.extras")
                    extras.execute_values = MagicMock()
                    with patch.dict(sys.modules, {"psycopg2": driver, "psycopg2.extras": extras}), patch.object(m, "_capture_source_snapshot", return_value=(manifest, sessions, messages, None)) as capture:
                        kwargs = dict(provider="xai", shard_id="xai-0001", database_url="synthetic", batch_size=batch)
                        if error:
                            with self.assertRaisesRegex(RuntimeError, "^"+error+"$"):
                                m.load_building_generation(Path("unused"), **kwargs)
                            self.assertIs(conn.__exit__.call_args.args[0], RuntimeError)
                        else:
                            result = m.load_building_generation(Path("unused"), **kwargs)
                            self.assertEqual(result, {**manifest, "target_state": "BUILDING", "loaded_sessions": 1, "loaded_messages": 3})
                            conn.__exit__.assert_called_once_with(None, None, None)
                        capture.assert_called_once_with(Path("unused"), provider="xai", shard_id="xai-0001", require_verified=True)
                        driver.connect.assert_called_once_with("synthetic")
                        conn.close.assert_called_once()
                        self.assertEqual(cur.execute.call_count, 2)
                        self.assertEqual(cur.execute.call_args_list[0].args[1], (manifest["generation_id"], "xai-0001", "xai", manifest["source_manifest_sha256"], m.PROJECTION_SCHEMA_VERSION))
                        self.assertEqual(cur.execute.call_args_list[1].args[1], (manifest["generation_id"],)*3)
                        calls = extras.execute_values.call_args_list
                        self.assertEqual(calls[0].args[2], [(manifest["generation_id"], *sessions[0])])
                        self.assertEqual([c.args[2] for c in calls[1:]], [[(manifest["generation_id"], *r) for r in messages[i:i+batch]] for i in range(0, 3, batch)])
                        self.assertTrue(all(c.kwargs["page_size"] == batch for c in calls))

    def test_failed_insert_leaves_transaction_exception_and_closes_connection(self):
        manifest = {"generation_id": "a"*64, "source_manifest_sha256": "b"*64, "session_count": 1, "message_count": 1}
        conn, cur = MagicMock(), MagicMock()
        conn.__enter__.return_value = conn
        conn.__exit__.return_value = False
        conn.cursor.return_value.__enter__.return_value = cur
        driver = types.ModuleType("psycopg2")
        driver.connect = MagicMock(return_value=conn)
        extras = types.ModuleType("psycopg2.extras")
        failure = RuntimeError("synthetic insert failure")
        extras.execute_values = MagicMock(side_effect=[None, failure])
        with patch.dict(sys.modules, {"psycopg2": driver, "psycopg2.extras": extras}), patch.object(m, "_capture_source_snapshot", return_value=(manifest, [("s", "synthetic", "PARTIAL_SESSION_SLICE", 0, 0)], [("s", 0, "m", "user", "dialogue", 0, "synthetic")], None)):
            with self.assertRaises(RuntimeError) as caught:
                m.load_building_generation(Path("unused"), provider="xai", shard_id="xai-0001", database_url="synthetic")
            self.assertIs(caught.exception, failure)
            self.assertIs(conn.__exit__.call_args.args[1], failure)
            self.assertEqual(cur.execute.call_count, 1)
            conn.close.assert_called_once()
