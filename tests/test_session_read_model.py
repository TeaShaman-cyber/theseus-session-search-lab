"""Finite independent Unicode/codepoint oracle for SQLite pagination."""
import base64
import itertools
import json
import pathlib
import sqlite3
import tempfile
import unittest

from session_search.corpus_store import CorpusPaths, init_corpus_db
from session_search.session_read import read_session


ALPHABET = ("", "a", "é", "中", "🍵", "\x00", "a🍵é", "é\x00中")


def expected_page(rows, index, offset, limit, budget):
    # Work in complete Unicode strings, never UTF-8 byte slices or SQL.
    result = []
    for ordinal, text in rows[index:index + limit]:
        piece = text[offset:offset + budget]
        complete = offset + len(piece) == len(text)
        result.append((ordinal, piece, offset, len(text.encode("utf-8")), complete))
        budget -= len(piece)
        if complete:
            index += 1
            offset = 0
        else:
            offset += len(piece)
        if not complete or budget == 0:
            break
    return result, index, offset


class SessionReadModel(unittest.TestCase):
    def test_finite_page_model_matches_sqlite(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            db = CorpusPaths.from_root(root).db
            db.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(db) as con:
                init_corpus_db(con)
                fixtures = []
                for i, contents in enumerate(itertools.product(ALPHABET, repeat=2)):
                    sid = str(i)
                    rows = list(zip((2, 5), contents, strict=True))
                    fixtures.append((sid, rows))
                    con.execute("INSERT INTO sessions(session_id,title,coverage_state,coverage_reason) VALUES (?,?,?,?)",
                                (sid, "synthetic", "PARTIAL_SESSION_SLICE", "fixture"))
                    con.executemany("INSERT INTO messages(session_id,ordinal,message_id,local_identity,canonical_message_sha256,role,content_type,search_class,create_time,text) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                    [(sid, n, str(n), str(n), "0"*64, "user", "text", "dialogue", float(n), t)
                                     for n, t in rows])
            for sid, rows in fixtures:
                for start, limit, budget in itertools.product((0, 3, 6), (1, 2), (1, 2, 3, 4)):
                    with self.subTest(sid=sid, start=start, limit=limit, budget=budget):
                        index = sum(n < start for n, _ in rows)
                        offset = 0
                        cursor = None
                        for page_no in range(10):
                            expected, index, offset = expected_page(rows, index, offset, limit, budget)
                            actual = read_session(root, sid, cursor=cursor,
                                                  start_ordinal=start if page_no == 0 else 0,
                                                  limit=limit, max_chars=budget)
                            observed = [(m["ordinal"], m["text"], m["text_offset"],
                                         m["text_total_bytes"], m["complete_message"])
                                        for m in actual["messages"]]
                            self.assertEqual(observed, expected)
                            self.assertEqual(actual["session_coverage"], "PARTIAL_SESSION_SLICE")
                            self.assertEqual(actual["has_more"], index < len(rows))
                            if index == len(rows):
                                self.assertIsNone(actual["next_cursor"])
                                break
                            self.assertIsNotNone(actual["next_cursor"])
                            self.assertNotEqual(actual["next_cursor"], cursor)
                            cursor = actual["next_cursor"]
                            payload = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
                            # Cursor may point to a gap immediately after a complete message.
                            next_ordinal = rows[index][0] if offset else expected[-1][0] + 1
                            self.assertEqual(payload, {
                                "v": 2, "s": sid, "rev": actual["projection_stamp"],
                                "o": next_ordinal, "offset": offset,
                                "byte_offset": len(rows[index][1][:offset].encode("utf-8")),
                            })
                        else:
                            self.fail("pagination did not terminate")

    def test_bounds_validation_order_before_projection_access(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            cases = [
                ("", {"limit": 0}, "SESSION_OUT_OF_BOUNDS"),
                ("s", {"limit": True, "max_chars": 0}, "LIMIT_OUT_OF_BOUNDS"),
                ("s", {"max_chars": False, "start_ordinal": -1}, "CHAR_BUDGET_OUT_OF_BOUNDS"),
                ("s", {"start_ordinal": -1, "cursor": "invalid"}, "ORDINAL_OUT_OF_BOUNDS"),
                ("s", {"start_ordinal": 1, "cursor": "invalid"}, "CURSOR_AND_START_CONFLICT"),
                ("s", {"cursor": "invalid"}, "PROJECTION_UNAVAILABLE"),
            ]
            for sid, kwargs, reason in cases:
                with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, "^" + reason + "$"):
                    read_session(root, sid, **kwargs)


    def test_corrupted_utf8_fails_closed_instead_of_returning_empty_text(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            db = CorpusPaths.from_root(root).db
            db.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(db) as con:
                init_corpus_db(con)
                con.execute("INSERT INTO sessions(session_id,title,coverage_state,coverage_reason) VALUES (?,?,?,?)",
                            ("s", "synthetic", "PARTIAL_SESSION_SLICE", "fixture"))
                con.execute("INSERT INTO messages(session_id,ordinal,message_id,local_identity,canonical_message_sha256,role,content_type,search_class,create_time,text) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            ("s", 0, "m", "m", "0"*64, "user", "text", "dialogue", 1.0, b""))
            # Deliberately corrupt a disposable projection, not an accepted artifact.
            # Invalid leading byte and incomplete first codepoint must both fail.
            for damaged in (bytes([255]), bytes([228])):
                with sqlite3.connect(db) as con:
                    con.execute("UPDATE messages SET text=?", (damaged,))
                with self.subTest(damaged=damaged), self.assertRaisesRegex(ValueError, "^PROJECTION_INVALID_UTF8$"):
                    read_session(root, "s", limit=1, max_chars=1)
