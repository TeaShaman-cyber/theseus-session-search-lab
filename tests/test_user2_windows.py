"""Full token coverage and bounded local USER2 document encoding."""

import unittest
from unittest.mock import Mock

from session_search.local_semantic import RECIPE
from session_search.local_user2 import User2Encoder
from session_search.user2_windows import (
    WINDOW_RECIPE,
    plan_windows,
    plan_documents,
)

PREFIX = [1, 2, 3, 4, 5]
CLS, SEP = 50281, 50282


class FakeTokenizer:
    cls_token_id, sep_token_id, pad_token_id = CLS, SEP, 50283
    truncation_side = "right"
    padding_side = "right"

    def __call__(self, value, **kwargs):
        if value == "search_document:":
            return {"input_ids": PREFIX}
        assert value.startswith("search_document: ")
        assert kwargs["truncation"] is False
        body = [int(x) for x in value[len("search_document: ") :].split()]
        return {"input_ids": [CLS, *PREFIX, *body, SEP]}


def source(length):
    return " ".join(str(i + 100) for i in range(length))


class User2WindowsTest(unittest.TestCase):
    def test_exact_token_cover_and_nonredundant_terminal_window(self):
        for length, expected in (
            (0, [(0, 0)]),
            (505, [(0, 505)]),
            (506, [(0, 505), (473, 506)]),
            (978, [(0, 505), (473, 978)]),
            (979, [(0, 505), (473, 978), (946, 979)]),
        ):
            with self.subTest(length=length):
                body = list(range(100, 100 + length))
                rows = plan_windows([CLS, *PREFIX, *body, SEP], PREFIX, CLS, SEP)
                self.assertEqual([(r.start, r.end) for r in rows], expected)
                restored = []
                for row in rows:
                    self.assertLessEqual(len(row.input_ids), 512)
                    self.assertEqual(
                        row.input_ids, (CLS, *PREFIX, *body[row.start : row.end], SEP)
                    )
                    overlap = len(restored) - row.start
                    self.assertEqual(
                        tuple(restored[row.start :]), row.input_ids[6 : 6 + overlap]
                    )
                    restored.extend(row.input_ids[6 + overlap : -1])
                self.assertEqual(restored, body)

    def test_recipe_is_not_legacy_single_vector(self):
        self.assertNotEqual(WINDOW_RECIPE, RECIPE)
        self.assertIn("512", WINDOW_RECIPE)
        self.assertIn("32", WINDOW_RECIPE)

    def test_invalid_prefix_and_document_budget(self):
        with self.assertRaisesRegex(ValueError, "WINDOW_PREFIX"):
            plan_windows([CLS, 0, *PREFIX, SEP], PREFIX, CLS, SEP)
        with self.assertRaisesRegex(ValueError, "WINDOW_DOCUMENT_BUDGET"):
            plan_windows([CLS, *PREFIX, *range(31000), SEP], PREFIX, CLS, SEP)

    def test_plan_documents_full_coverage_and_total_budget(self):
        tok = FakeTokenizer()
        plans = plan_documents(tok, [source(505), source(506)])
        self.assertEqual([len(p) for p in plans], [1, 2])
        with self.assertRaisesRegex(ValueError, "WINDOW_REQUEST_BUDGET"):
            plan_documents(tok, [source(30000)] * 3)
        for texts in ([], [" "], ["x" * 1048577], ["x"] * 9):
            with self.assertRaises(ValueError):
                plan_documents(tok, texts)

    def test_encode_windows_preserves_grouping_and_batch_bound(self):
        encoder = User2Encoder.__new__(User2Encoder)
        encoder.tokenizer = FakeTokenizer()
        calls = []

        def encode(rows):
            calls.append(rows)
            return [[1.0] + [0.0] * 383 for _ in rows]

        encoder._encode_token_rows = encode
        result = encoder.encode_windows([source(5000), source(506)])
        self.assertEqual(result["recipe"], WINDOW_RECIPE)
        groups = result["documents"]
        self.assertEqual([len(g) for g in groups], [11, 2])
        self.assertEqual([len(c) for c in calls], [8, 5])
        self.assertEqual(groups[0][-1]["end"], 5000)
        self.assertEqual(groups[1][1]["start"], 473)
        self.assertEqual(groups[1][1]["vector"], [1.0] + [0.0] * 383)

    def test_reject_entire_request_before_inference(self):
        encoder = User2Encoder.__new__(User2Encoder)
        encoder.tokenizer = FakeTokenizer()
        encoder._encode_token_rows = Mock(side_effect=AssertionError("inference"))
        with self.assertRaisesRegex(ValueError, "WINDOW_REQUEST_BUDGET"):
            encoder.encode_windows([source(30000)] * 3)
        encoder._encode_token_rows.assert_not_called()

    def test_long_stream_covers_all_170_windows_in_bounded_batches(self):
        encoder = User2Encoder.__new__(User2Encoder)
        encoder.tokenizer = FakeTokenizer()
        calls = []

        def encode(rows):
            calls.append(len(rows))
            return [[1.0] + [0.0] * 383 for _ in rows]

        encoder._encode_token_rows = encode
        text = source(80057)
        recipe, stream = encoder.encode_window_stream(text)
        self.assertEqual(recipe, WINDOW_RECIPE)
        self.assertEqual(calls, [])
        first = next(stream)
        self.assertEqual(calls, [8])
        rows = [first, *stream]
        self.assertEqual(len(rows), 170)
        self.assertEqual(calls, [8] * 21 + [2])
        self.assertEqual(
            [(r["start"], r["end"]) for r in rows],
            [(473 * i, min(473 * i + 505, 80057)) for i in range(170)],
        )
        with self.assertRaisesRegex(ValueError, "WINDOW_DOCUMENT_BUDGET"):
            encoder.encode_windows([text])

    def test_stream_admission_and_short_parity(self):
        encoder = User2Encoder.__new__(User2Encoder)
        encoder.tokenizer = FakeTokenizer()
        encoder._encode_token_rows = Mock(return_value=[[1.0] + [0.0] * 383])
        with self.assertRaisesRegex(ValueError, "WINDOW_DOCUMENT_BUDGET"):
            encoder.encode_window_stream(source(122000))
        encoder._encode_token_rows.assert_not_called()
        recipe, rows = encoder.encode_window_stream(source(50))
        self.assertEqual(
            {"recipe": recipe, "documents": [list(rows)]},
            encoder.encode_windows([source(50)]),
        )

    def test_invalid_vector_roster_and_norm(self):
        encoder = User2Encoder.__new__(User2Encoder)
        encoder.tokenizer = FakeTokenizer()
        for vectors, code in (([], "VECTOR_ROSTER"), ([[0.0] * 384], "VECTOR_NORM")):
            encoder._encode_token_rows = Mock(return_value=vectors)
            with self.assertRaisesRegex(ValueError, code):
                encoder.encode_windows([source(3)])


if __name__ == "__main__":
    unittest.main()
