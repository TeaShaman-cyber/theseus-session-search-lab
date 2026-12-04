import unittest

from postgres_encoding_reference import compare, sample


class EncodingReferenceTest(unittest.TestCase):
    def test_exact_bits_and_distinct_json_representations(self):
        expected = [("fixture", 1.0), ("fixture", -0.0)]
        observed = [
            [0, "1", "3ff0000000000000"],
            [1, "-0", "8000000000000000"],
        ]
        result = compare(expected, observed)
        self.assertEqual(
            result["total"],
            {
                "total": 2,
                "bit_exact": 2,
                "native_json_exact": 0,
                "suffix_normalized_exact": 2,
            },
        )

    def test_incomplete_or_wrong_bits_cannot_pass(self):
        expected = [("fixture", -0.0)]
        for observed in ([], [[0, "0", "0000000000000000"]]):
            with self.subTest(observed=observed), self.assertRaises(ValueError):
                compare(expected, observed)

    def test_sample_retains_historical_case_count(self):
        self.assertEqual(len(sample()), 6193)
