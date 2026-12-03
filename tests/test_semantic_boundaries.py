import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "experiments/052-semantic-boundaries"))
from boundary_probe import representation, complete_fact, reassemble, rank_sources


class BoundaryTests(unittest.TestCase):
    def test_exact_body_coverage_and_caps(self):
        body = list(range(1200))
        for cap, overlap in ((256,0),(256,32),(512,0),(512,32),(512,64),(1024,64)):
            rows = representation(body, [1,2], 3, 4, cap, overlap)
            self.assertEqual(reassemble(rows, 1200, 3), body)
            self.assertTrue(all(len(ids) <= cap for _,_,ids in rows))

    def test_coverage_is_distinct_from_whole_fact(self):
        body = list(range(1200))
        plain = representation(body, [1,2,3,4,5], 6, 7, 512, 0)
        overlap = representation(body, [1,2,3,4,5], 6, 7, 512, 32)
        self.assertFalse(complete_fact(plain, 500, 515))
        self.assertTrue(complete_fact(overlap, 500, 515))
        self.assertEqual(reassemble(plain,1200,6),body)

    def test_incomplete_representation_fails_reassembly(self):
        rows = representation(list(range(1200)), [1,2], 3, 4, 512,64)
        with self.assertRaises(ValueError):
            reassemble([rows[0],rows[-1]],1200,3)

    def test_source_max_and_tie(self):
        self.assertEqual(rank_sources({2:[.4,.9],1:[.9],0:[.8]}),[1,2,0])

if __name__ == "__main__":
    unittest.main()
