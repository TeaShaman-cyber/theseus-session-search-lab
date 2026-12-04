import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider
from test_corpus_store import _message, _write_capture
from test_qdrant_index import FakeCollection, basis

from session_search.corpus_store import ingest_artifact
from session_search.qdrant_index import QdrantIndex
from session_search.semantic_operator import main, operator_refresh, operator_search
from session_search.semantic_pages import (
    SNAPSHOT_NAME,
    close_search,
    continue_search,
    start_search,
)


class SemanticPagesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.corpus = self.root / "corpus"
        self.receipts = self.root / "receipts"
        self.snapshots = self.root / "snapshots"
        self.snapshots.mkdir(mode=0o700)
        self.texts = [
            "Evidence alpha unique body",
            "Свидетельство beta 🍵",
            "Evidence gamma unique body",
        ]
        ingest_artifact(
            _write_capture(
                self.root / "one.zip",
                "session-a",
                [
                    _message("m1", self.texts[0], 1.0, role="user"),
                    _message(None, self.texts[1], 2.0),
                    _message("m3", self.texts[0], 3.0),
                    _message("m4", self.texts[2], 4.0),
                ],
            ),
            self.corpus,
        )
        self.transport = FakeCollection()
        self.index = QdrantIndex(
            self.transport,
            NoOpTracerProvider().get_tracer("test"),
            NoOpMeterProvider().get_meter("test"),
        )
        self.calls = []

    def encode(self, request, **kwargs):
        self.calls.append(request["kind"])
        return {
            "recipe": request["recipe"],
            "vectors": [basis(self.texts.index(t)) for t in request["texts"]],
        }

    def start(self, **kwargs):
        return start_search(
            self.corpus,
            self.receipts,
            self.index,
            self.encode,
            self.texts[0],
            self.snapshots,
            **kwargs,
        )

    def ready(self):
        operator_refresh(self.corpus, self.receipts, self.index, self.encode)

    def test_deep_capture_fifty_preserves_fixed_roster_and_old_search_limit(self):
        extra = [f"Synthetic distinct candidate {i}" for i in range(53)]
        self.texts.extend(extra)
        ingest_artifact(
            _write_capture(
                self.root / "extra.zip",
                "extra-session",
                [
                    _message(f"extra-{i}", text, float(i + 10))
                    for i, text in enumerate(extra)
                ],
            ),
            self.corpus,
        )
        self.ready()
        for invalid in (51, True, 0):
            with self.assertRaisesRegex(ValueError, "RESULT_LIMIT_INVALID"):
                self.start(candidate_budget=invalid)
        with self.assertRaisesRegex(ValueError, "RESULT_LIMIT_INVALID"):
            operator_search(
                self.corpus,
                self.receipts,
                self.index,
                self.encode,
                self.texts[0],
                limit=21,
            )
        first = self.start(candidate_budget=50, page_size=5)
        self.assertEqual(first["captured_count"], 50)
        self.assertEqual(first["candidate_budget"], 50)
        query_calls = [
            c for c in self.transport.calls if c[1] == "/points/query?consistency=all"
        ]
        self.assertEqual(len(query_calls), 1)
        self.assertEqual(query_calls[0][2]["limit"], 50)
        seen = list(first["groups"])
        page = first
        pages = 1
        old_calls = len(self.calls), len(self.transport.calls)
        while page["next_cursor"] is not None:
            page = continue_search(self.corpus, self.snapshots, page["next_cursor"])
            seen.extend(page["groups"])
            pages += 1
        self.assertTrue(page["exhausted"])
        self.assertEqual(pages, 10)
        self.assertEqual(len({g["text"] for g in seen}), 50)
        self.assertEqual(seen[0]["text"], self.texts[0])
        self.assertEqual((len(self.calls), len(self.transport.calls)), old_calls)

    def test_historical_replay_after_ingest_without_projection_read(self):
        self.ready()
        expected = operator_search(
            self.corpus, self.receipts, self.index, self.encode, self.texts[0], limit=3
        )["groups"]
        first = self.start(source_mode="historical", candidate_budget=3, page_size=1)
        self.assertEqual(first["groups"], expected[:1])
        self.assertEqual(first["evidence_scope"], "CAPTURED_ARTIFACT_READBACK")
        self.assertEqual(
            first["verification_level"], "selected_accepted_artifact_readback"
        )
        self.assertEqual(first["projection_currentness"], "NOT_RECHECKED")
        raw = (self.snapshots / SNAPSHOT_NAME).read_text()
        for text in self.texts:
            self.assertNotIn(text, raw)
        ingest_artifact(
            _write_capture(
                self.root / "later.zip", "later", [_message("n", "later", 10.0)]
            ),
            self.corpus,
        )
        calls = len(self.calls), len(self.transport.calls)
        with (
            mock.patch(
                "session_search.semantic_pages._optional_byte_witness",
                side_effect=AssertionError("current witness"),
            ),
            mock.patch(
                "session_search.semantic_pages.read_session",
                side_effect=AssertionError("projection reader"),
            ),
        ):
            self.assertEqual(continue_search(self.corpus, self.snapshots), first)
            seen = list(first["groups"])
            page = first
            while page["next_cursor"] is not None:
                page = continue_search(self.corpus, self.snapshots, page["next_cursor"])
                seen.extend(page["groups"])
            self.assertEqual(seen, expected)
            self.assertTrue(page["exhausted"])
        self.assertEqual((len(self.calls), len(self.transport.calls)), calls)
        self.assertEqual(
            close_search(self.corpus, self.snapshots), {"status": "CLOSED"}
        )

    def test_historical_rejects_nonrepresentative_source_corruption(self):
        from session_search.corpus_store import (
            CorpusPaths,
            read_accepted_ledger,
            accepted_entry_path,
        )

        ingest_artifact(
            _write_capture(
                self.root / "duplicate.zip",
                "z-duplicate",
                [_message(None, self.texts[0], 10.0)],
            ),
            self.corpus,
        )
        self.ready()
        first = self.start(source_mode="historical", page_size=1)
        self.assertEqual(first["groups"][0]["occurrence_count"], 3)
        self.assertEqual(
            first["groups"][0]["representative"]["session_id"], "session-a"
        )
        paths = CorpusPaths.from_root(self.corpus)
        key = next(
            k
            for k, entry in read_accepted_ledger(paths).items()
            if entry["session_id"] == "z-duplicate"
        )
        ledger = accepted_entry_path(paths, key)
        original = ledger.read_bytes()
        doc = json.loads(original)
        doc["accepted_at"] = "2000-01-01T00:00:00Z"
        ledger.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "HISTORICAL_LEDGER_CHANGED"):
            continue_search(self.corpus, self.snapshots)
        ledger.write_bytes(original)
        blob = paths.artifacts_sha256 / (key + ".zip")
        raw = blob.read_bytes()
        blob.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
        with self.assertRaisesRegex(RuntimeError, "FAILED_INTEGRITY"):
            continue_search(self.corpus, self.snapshots)
        blob.write_bytes(raw)
        self.assertEqual(continue_search(self.corpus, self.snapshots), first)

    def test_historical_budget_failure_never_publishes_partial_capture(self):
        from session_search.artifact import ArtifactReadBudget

        self.ready()
        with mock.patch(
            "session_search.semantic_history.ArtifactReadBudget",
            return_value=ArtifactReadBudget(remaining_bytes=1),
        ):
            with self.assertRaisesRegex(ValueError, "ARTIFACT_READ_BUDGET"):
                self.start(source_mode="historical")
        self.assertFalse((self.snapshots / SNAPSHOT_NAME).exists())
        self.assertFalse((self.corpus / "mutation.lock").exists())

    def test_historical_budget_is_explicit_and_shared_per_operation(self):
        from session_search.artifact import ArtifactReadBudget

        self.ready()
        with mock.patch(
            "session_search.semantic_history.ArtifactReadBudget",
            wraps=ArtifactReadBudget,
        ) as budget:
            first = self.start(source_mode="historical", page_size=1)
            self.assertEqual(continue_search(self.corpus, self.snapshots), first)
            self.assertEqual(
                budget.call_args_list, [mock.call(remaining_bytes=512 * 1024**2)] * 2
            )

    def test_historical_normalizes_each_artifact_once_per_operation(self):
        from session_search.corpus_store import _normalize_accepted_entry

        self.ready()
        with mock.patch(
            "session_search.semantic_history._normalize_accepted_entry",
            wraps=_normalize_accepted_entry,
        ) as normalize:
            first = self.start(source_mode="historical", page_size=3)
            self.assertEqual(normalize.call_count, 1)
            self.assertEqual(continue_search(self.corpus, self.snapshots), first)
            self.assertEqual(normalize.call_count, 2)

    def test_historical_snapshot_link_integrity_and_exact_source_match(self):
        from session_search.semantic_pages import _bytes, _sha

        self.ready()
        self.start(source_mode="historical", page_size=1)
        path = self.snapshots / SNAPSHOT_NAME
        doc = json.loads(path.read_text())
        doc["rows"][0]["source_links"][1]["page_position"] += 100
        path.write_bytes(_bytes(doc))
        with self.assertRaisesRegex(ValueError, "SNAPSHOT_INTEGRITY"):
            continue_search(self.corpus, self.snapshots)
        # Even a structurally valid but wrong source link cannot reproduce evidence.
        doc["sha256"] = _sha(_bytes({k: v for k, v in doc.items() if k != "sha256"}))
        path.write_bytes(_bytes(doc))
        with self.assertRaisesRegex(ValueError, "HISTORICAL_SOURCE_LINK_MISMATCH"):
            continue_search(self.corpus, self.snapshots)

    def test_historical_expiry_and_page_budget_refusal(self):
        from session_search.artifact import ArtifactReadBudget

        self.ready()
        first = self.start(source_mode="historical", page_size=1)
        with mock.patch(
            "session_search.semantic_history.ArtifactReadBudget",
            return_value=ArtifactReadBudget(remaining_bytes=1),
        ):
            with self.assertRaisesRegex(ValueError, "ARTIFACT_READ_BUDGET"):
                continue_search(self.corpus, self.snapshots)
        self.assertEqual(continue_search(self.corpus, self.snapshots), first)
        with mock.patch(
            "session_search.semantic_pages.time.time", return_value=first["expires_at"]
        ):
            with self.assertRaisesRegex(ValueError, "SNAPSHOT_EXPIRED"):
                continue_search(self.corpus, self.snapshots)
            self.assertEqual(
                close_search(self.corpus, self.snapshots), {"status": "CLOSED"}
            )

    def test_historical_blocked_group_reference_is_captured_not_current(self):
        self.ready()
        page = self.start(source_mode="historical", max_occurrences=1, page_size=1)
        self.assertEqual(page["status"], "BLOCKED_GROUP_BUDGET")
        self.assertEqual(page["blocked_reference_scope"], "CAPTURED_PROJECTION")
        self.assertFalse(page["exhausted"])
        self.assertIsNone(page["next_cursor"])

    def test_exact_pages_and_replay_without_retrieval(self):
        self.ready()
        expected = operator_search(
            self.corpus, self.receipts, self.index, self.encode, self.texts[0], limit=3
        )["groups"]
        first = self.start(candidate_budget=3, page_size=1)
        self.assertEqual(first["groups"], expected[:1])
        self.assertEqual(first["coverage"], "BOUNDED_CANDIDATES_ONLY")
        self.assertEqual(first["evidence_status"], "UNADJUDICATED")
        self.assertFalse(first["exhausted"])
        old_calls = len(self.calls)
        old_backend = len(self.transport.calls)
        self.assertEqual(continue_search(self.corpus, self.snapshots), first)
        seen = list(first["groups"])
        page = first
        while page["next_cursor"] is not None:
            page = continue_search(self.corpus, self.snapshots, page["next_cursor"])
            seen.extend(page["groups"])
        self.assertTrue(page["exhausted"])
        self.assertEqual(seen, expected)
        self.assertEqual(len(self.calls), old_calls)
        self.assertEqual(len(self.transport.calls), old_backend)
        raw = (self.snapshots / SNAPSHOT_NAME).read_text()
        for text in self.texts:
            self.assertNotIn(text, raw)
        self.assertEqual((self.snapshots / SNAPSHOT_NAME).stat().st_mode & 0o777, 0o600)

    def test_source_change_and_expiry_fail_closed(self):
        self.ready()
        first = self.start(page_size=1)
        with mock.patch(
            "session_search.semantic_pages.time.time", return_value=first["expires_at"]
        ):
            with self.assertRaisesRegex(ValueError, "EXPIRED"):
                continue_search(self.corpus, self.snapshots)
        ingest_artifact(
            _write_capture(
                self.root / "two.zip", "session-b", [_message("n1", "later", 9.0)]
            ),
            self.corpus,
        )
        with self.assertRaisesRegex(ValueError, "STALE_SOURCE"):
            continue_search(self.corpus, self.snapshots)
        self.assertFalse((self.corpus / "mutation.lock").exists())

    def test_blocked_group_and_close_without_backend(self):
        self.ready()
        first = self.start(max_occurrences=1, page_size=1)
        self.assertEqual(first["status"], "BLOCKED_GROUP_BUDGET")
        self.assertFalse(first["exhausted"])
        self.assertEqual(first["blocked_reference"]["message_id"], "m1")
        self.assertIsNone(first["next_cursor"])
        self.assertEqual(close_search(self.corpus, self.snapshots)["status"], "CLOSED")
        self.assertFalse((self.snapshots / SNAPSHOT_NAME).exists())

    def test_no_overwrite_and_integrity(self):
        self.ready()
        self.start()
        p = self.snapshots / SNAPSHOT_NAME
        raw = p.read_bytes()
        old = len(self.calls)
        with self.assertRaisesRegex(ValueError, "SNAPSHOT_EXISTS"):
            self.start()
        self.assertEqual(p.read_bytes(), raw)
        self.assertEqual(len(self.calls), old)
        doc = json.loads(raw)
        doc["candidate_budget"] = 1
        p.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "INTEGRITY"):
            continue_search(self.corpus, self.snapshots)
        with self.assertRaisesRegex(ValueError, "INTEGRITY"):
            close_search(self.corpus, self.snapshots)
        self.assertTrue(p.exists())

    def test_missing_ready_does_not_publish(self):
        with self.assertRaisesRegex(ValueError, "READY_RECEIPT_MISSING"):
            self.start()
        self.assertFalse((self.snapshots / SNAPSHOT_NAME).exists())
        self.assertEqual(self.calls, [])

    def test_cursor_is_bound_to_snapshot_and_page_start(self):
        self.ready()
        first = self.start(candidate_budget=3, page_size=1)
        cursor = first["next_cursor"]
        for invalid in (
            cursor + "x",
            cursor.rsplit(".", 1)[0] + ".3",
            "v1." + "0" * 64 + ".1",
        ):
            with (
                self.subTest(cursor=invalid),
                self.assertRaisesRegex(ValueError, "CURSOR_INVALID"),
            ):
                continue_search(self.corpus, self.snapshots, invalid)
        close_search(self.corpus, self.snapshots)
        self.start(candidate_budget=3, page_size=2)
        with self.assertRaisesRegex(ValueError, "CURSOR_INVALID"):
            continue_search(self.corpus, self.snapshots, cursor)

    def test_closed_cursor_cannot_reopen_same_query_at_same_time(self):
        self.ready()
        with mock.patch("session_search.semantic_pages.time.time", return_value=12345):
            first = self.start(page_size=1)
            close_search(self.corpus, self.snapshots)
            second = self.start(page_size=1)
            self.assertNotEqual(first["next_cursor"], second["next_cursor"])
            with self.assertRaisesRegex(ValueError, "CURSOR_INVALID"):
                continue_search(self.corpus, self.snapshots, first["next_cursor"])

    def test_capture_admission_is_atomic_and_not_truncated(self):
        self.ready()
        with mock.patch("session_search.semantic_pages.MAX_CAPTURE_OCCURRENCES", 1):
            with self.assertRaisesRegex(ValueError, "SNAPSHOT_CAPTURE_BUDGET"):
                self.start(max_occurrences=1)
        self.assertFalse((self.snapshots / SNAPSHOT_NAME).exists())
        self.assertFalse((self.corpus / "mutation.lock").exists())

    def test_pending_publication_blocks_before_retrieval(self):
        from session_search.semantic_pages import PENDING_NAME

        self.ready()
        pending = self.snapshots / PENDING_NAME
        pending.write_bytes(b"incomplete")
        calls, backend = len(self.calls), len(self.transport.calls)
        with self.assertRaisesRegex(ValueError, "SNAPSHOT_PENDING"):
            self.start()
        self.assertEqual(pending.read_bytes(), b"incomplete")
        self.assertFalse((self.snapshots / SNAPSHOT_NAME).exists())
        self.assertEqual((len(self.calls), len(self.transport.calls)), (calls, backend))

    def test_private_snapshot_and_wrong_corpus_rejected(self):
        self.ready()
        self.start()
        path = self.snapshots / SNAPSHOT_NAME
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "SNAPSHOT_NOT_PRIVATE"):
            continue_search(self.corpus, self.snapshots)
        path.chmod(0o600)
        other = self.root / "other-corpus"
        ingest_artifact(
            _write_capture(
                self.root / "other.zip", "other", [_message("n", "other", 1.0)]
            ),
            other,
        )
        with self.assertRaisesRegex(ValueError, "SNAPSHOT_SOURCE_MISMATCH"):
            close_search(other, self.snapshots)
        self.assertTrue(path.exists())

    def test_cli_start_and_local_mode_requirement(self):
        self.ready()
        for mode, expected in (("http", 1), ("local", 0)):
            out, err = io.StringIO(), io.StringIO()
            with (
                mock.patch.dict(
                    "os.environ",
                    {
                        "SESSION_SEARCH_EMBEDDING_MODE": mode,
                        "SESSION_SEARCH_SEMANTIC_RECEIPT_DIR": str(self.receipts),
                    },
                ),
                mock.patch(
                    "session_search.semantic_operator._index_from_env",
                    return_value=self.index,
                ),
                mock.patch(
                    "session_search.semantic_operator._execute_from_env",
                    return_value=self.encode,
                ),
                mock.patch("sys.stdin", io.StringIO(self.texts[0])),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                rc = main(
                    [
                        "--corpus",
                        str(self.corpus),
                        "search-start",
                        "--snapshot-dir",
                        str(self.snapshots),
                        "--candidate-budget",
                        "3",
                        "--page-size",
                        "1",
                    ]
                )
            self.assertEqual(rc, expected)
            if expected:
                self.assertEqual(out.getvalue(), "")
                self.assertIn("SEARCH_LOCAL_MODE_REQUIRED", err.getvalue())
                self.assertFalse((self.snapshots / SNAPSHOT_NAME).exists())
            else:
                self.assertEqual(
                    json.loads(out.getvalue())["groups"][0]["text"], self.texts[0]
                )
                self.assertEqual(err.getvalue(), "")

    def test_cli_page_and_close_do_not_configure_backend(self):
        self.ready()
        first = self.start(page_size=1)
        for command, extra in [
            ("search-page", ["--cursor", first["next_cursor"]]),
            ("search-close", []),
        ]:
            out, err = io.StringIO(), io.StringIO()
            with (
                mock.patch(
                    "session_search.semantic_operator._index_from_env",
                    side_effect=AssertionError("backend"),
                ),
                mock.patch(
                    "session_search.semantic_operator._execute_from_env",
                    side_effect=AssertionError("encoder"),
                ),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                rc = main(
                    [
                        "--corpus",
                        str(self.corpus),
                        command,
                        "--snapshot-dir",
                        str(self.snapshots),
                        *extra,
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(err.getvalue(), "")
            self.assertIn("status", json.loads(out.getvalue()))


if __name__ == "__main__":
    unittest.main()
