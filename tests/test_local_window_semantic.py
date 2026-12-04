"""Snapshot-bound local window sidecar: rank groups before top-K."""

import math
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from session_search.corpus_store import ingest_artifact
from session_search.local_semantic import build as build_head, retrieve as retrieve_head
from session_search.local_user2 import User2Encoder
from session_search.local_window_semantic import build, retrieve
from session_search.user2_windows import WINDOW_RECIPE
from tests.test_corpus_store import _message, _write_capture
from tests.test_user2_windows import FakeTokenizer


class Encoder(User2Encoder):
    def __init__(self):
        self.tokenizer = FakeTokenizer()
        self.document_calls = 0

    def _encode_token_rows(self, rows):
        self.document_calls += 1
        return [
            [1.0, 0.0] + [0.0] * 382
            if 100 in row
            else [0.8, 0.6] + [0.0] * 382
            if 200 in row
            else [0.0, 1.0] + [0.0] * 382
            for row in rows
        ]

    def encode(self, texts, *, query):
        return [[1.0] + [0.0] * 383 for _ in texts]


class LocalWindowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.corpus = self.root / "corpus"
        self.index = self.root / "windows.sqlite3"
        self.long = " ".join(["100"] * 1200)
        self.encoder = Encoder()
        ingest_artifact(
            _write_capture(
                self.root / "a.zip",
                "a",
                [
                    _message("a1", self.long, 1.0),
                    _message("a2", "200", 2.0),
                    _message(None, self.long, 3.0),
                    _message("a3", "300", 4.0),
                ],
            ),
            self.corpus,
        )

    def test_group_before_top_k_and_keep_occurrences(self):
        receipt = build(self.corpus, self.index, self.encoder, max_texts=3)
        self.assertEqual(receipt["recipe"], WINDOW_RECIPE)
        self.assertEqual(receipt["indexed_texts"], 3)
        self.assertEqual(receipt["indexed_windows"], 5)
        calls = self.encoder.document_calls
        result = retrieve(self.corpus, self.index, self.encoder, "query", limit=2)
        self.assertEqual([g["text"] for g in result["groups"]], [self.long, "200"])
        self.assertEqual(
            {o["message_id"] for o in result["groups"][0]["occurrences"]}, {"a1", None}
        )
        self.assertEqual(
            result["groups"][0]["winning_window"], {"start": 0, "end": 505}
        )
        self.assertTrue(
            math.isclose(
                result["groups"][1]["representative"]["score"], 0.8, abs_tol=1e-6
            )
        )
        self.assertEqual(self.encoder.document_calls, calls)
        self.assertEqual(self.index.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(self.long.encode(), self.index.read_bytes())

    def test_interior_window_wins_and_ties_use_earliest_interval(self):
        interior = " ".join(["300"] * 600 + ["100"] * 10 + ["300"] * 600)
        ingest_artifact(
            _write_capture(
                self.root / "interior.zip", "b", [_message("b1", interior, 6.0)]
            ),
            self.corpus,
        )
        build(self.corpus, self.index, self.encoder, max_texts=4, session_id="b")
        result = retrieve(self.corpus, self.index, self.encoder, "query", limit=1)
        self.assertEqual(result["groups"][0]["text"], interior)
        self.assertEqual(
            result["groups"][0]["winning_window"], {"start": 473, "end": 978}
        )

    def test_shifted_interval_is_not_a_valid_complete_roster(self):
        build(self.corpus, self.index, self.encoder, max_texts=3)
        with sqlite3.connect(self.index) as db:
            db.execute("UPDATE windows SET start=474 WHERE start=473")
        with self.assertRaisesRegex(ValueError, "WINDOW_ROSTER"):
            retrieve(self.corpus, self.index, self.encoder, "query")

    def test_partial_scope_and_stale(self):
        receipt = build(
            self.corpus, self.index, self.encoder, max_texts=1, session_id="a"
        )
        self.assertEqual(receipt["coverage"], "PARTIAL")
        self.assertEqual(
            retrieve(self.corpus, self.index, self.encoder, "query")["coverage"],
            "PARTIAL",
        )
        ingest_artifact(
            _write_capture(self.root / "b.zip", "b", [_message("b", "400", 5.0)]),
            self.corpus,
        )
        with self.assertRaisesRegex(ValueError, "SOURCE_MISMATCH"):
            retrieve(self.corpus, self.index, self.encoder, "query")

    def test_missing_terminal_window_rejected_even_with_adjusted_count(self):
        build(self.corpus, self.index, self.encoder, max_texts=3)
        with sqlite3.connect(self.index) as db:
            db.execute("DELETE FROM windows WHERE start=946")
            db.execute("UPDATE meta SET value='4' WHERE key='windows'")
        with self.assertRaisesRegex(ValueError, "WINDOW_ROSTER"):
            retrieve(self.corpus, self.index, self.encoder, "query")

    def test_vector_digest_and_recipe_rejected(self):
        build(self.corpus, self.index, self.encoder, max_texts=3)
        with sqlite3.connect(self.index) as db:
            db.execute("UPDATE windows SET vector=zeroblob(1536) WHERE start=473")
        with self.assertRaisesRegex(ValueError, "VECTOR_DIGEST"):
            retrieve(self.corpus, self.index, self.encoder, "query")
        with self.assertRaisesRegex(ValueError, "INDEX_FORMAT"):
            retrieve_head(self.corpus, self.index, self.encoder, "query")
        legacy = self.root / "head.sqlite3"
        build_head(self.corpus, legacy, self.encoder, max_texts=3)
        with self.assertRaisesRegex(ValueError, "INDEX_FORMAT"):
            retrieve(self.corpus, legacy, self.encoder, "query")

    def test_budget_and_no_clobber(self):
        with patch("session_search.local_window_semantic.MAX_INDEX_WINDOWS", 2):
            with self.assertRaisesRegex(ValueError, "INDEX_WINDOW_BUDGET"):
                build(self.corpus, self.index, self.encoder, max_texts=3)
        self.assertFalse(self.index.exists())
        build(self.corpus, self.index, self.encoder, max_texts=3)
        before = self.index.read_bytes()
        with self.assertRaisesRegex(ValueError, "INDEX_EXISTS"):
            build(self.corpus, self.index, self.encoder, max_texts=3)
        self.assertEqual(self.index.read_bytes(), before)

    def test_long_stream_index_retains_final_interval(self):
        text = " ".join(["300"] * 80056 + ["100"])
        ingest_artifact(
            _write_capture(
                self.root / "long.zip", "long", [_message("long", text, 6.0)]
            ),
            self.corpus,
        )
        receipt = build(
            self.corpus, self.index, self.encoder, max_texts=1, session_id="long"
        )
        self.assertEqual(receipt["indexed_windows"], 170)
        result = retrieve(self.corpus, self.index, self.encoder, "query", limit=1)
        self.assertEqual(
            result["groups"][0]["winning_window"], {"start": 79937, "end": 80057}
        )

    def test_wrong_encoder_roster_cannot_publish(self):
        original = self.encoder.encode_window_stream

        def incomplete(text):
            recipe, rows = original(text)
            return recipe, iter(list(rows)[:-1])

        self.encoder.encode_window_stream = incomplete
        with self.assertRaisesRegex(ValueError, "WINDOW_ROSTER"):
            build(self.corpus, self.index, self.encoder, max_texts=3)
        self.assertFalse(self.index.exists())

    def test_late_stream_failure_cannot_publish(self):
        original = self.encoder.encode_window_stream

        def broken(text):
            recipe, rows = original(text)

            def fail():
                yield next(rows)
                raise RuntimeError("LATE_FAILURE")

            return recipe, fail()

        self.encoder.encode_window_stream = broken
        with self.assertRaisesRegex(RuntimeError, "LATE_FAILURE"):
            build(self.corpus, self.index, self.encoder, max_texts=3)
        self.assertFalse(self.index.exists())
        self.assertFalse(list(self.root.glob(".semantic-windows-*")))


if __name__ == "__main__":
    unittest.main()
