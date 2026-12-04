"""Offline readback resource and integrity contract."""

import unittest
import weakref

from bounded_verify import verify_readback


class Matrix(list):
    pass


class ReadbackTest(unittest.TestCase):
    def setUp(self):
        self.counts = [170, 170, 1, 100]
        self.hits = [
            {"id": str(i), "payload": {"windows": n}, "score": 0.5}
            for i, n in enumerate(self.counts)
        ]
        self.calls = []
        self.previous = []

    def read(self, ids):
        self.assertTrue(all(ref() is None for ref in self.previous))
        self.calls.append(ids)
        rows = []
        for i in reversed(ids):
            matrix = Matrix([[0.5]] * self.counts[int(i)])
            self.previous.append(weakref.ref(matrix))
            rows.append({**self.hits[int(i)], "vector": matrix})
        return rows

    def verify(self, hit, index, matrix):
        self.assertEqual(hit, self.hits[index])
        self.assertEqual(len(matrix), self.counts[index])
        return 0.0

    def test_verify_each_batch_and_release_before_next(self):
        result = verify_readback(self.read, self.hits, self.counts, self.verify)
        self.assertEqual(self.calls, [["0"], ["1", "2"], ["3"]])
        self.assertEqual(result["verified_documents"], 4)
        self.assertEqual(result["verified_windows"], 441)
        self.assertEqual(result["peak_batch_windows"], 171)
        self.assertEqual(result["max_error"], 0.0)
        self.assertTrue(all(ref() is None for ref in self.previous))

    def test_oversized_document_and_duplicate_id_refused_before_read(self):
        for hits, counts in (
            (self.hits, [170, 257, 1, 100]),
            ([self.hits[0], self.hits[0]], [1, 1]),
        ):
            with self.assertRaises(ValueError):
                verify_readback(self.read, hits, counts, self.verify)
            self.assertEqual(self.calls, [])

    def test_missing_duplicate_or_foreign_response(self):
        for rows in ([], [{"id": "0"}, {"id": "0"}], [{"id": "wrong"}]):
            with self.assertRaisesRegex(ValueError, "READBACK_ROSTER"):
                verify_readback(lambda ids: rows, self.hits, self.counts, self.verify)

    def test_payload_and_matrix_length_checked(self):
        for row, code in (
            (
                {**self.hits[0], "payload": {}, "vector": [[0.5]] * 170},
                "READBACK_PAYLOAD",
            ),
            ({**self.hits[0], "vector": []}, "READBACK_MATRIX"),
        ):
            with self.assertRaisesRegex(ValueError, code):
                verify_readback(lambda ids: [row], self.hits, self.counts, self.verify)

    def test_bad_verification_result_rejected(self):
        for error in (float("nan"), float("inf"), -1, 0.001):
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, "READBACK_SCORE"):
                    verify_readback(
                        self.read, self.hits, self.counts, lambda *args: error
                    )


if __name__ == "__main__":
    unittest.main()
