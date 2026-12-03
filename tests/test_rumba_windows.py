import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'experiments/051-rumba-windows'))
from windows_probe import spans, window_ids, rank_sessions


class WindowTest(unittest.TestCase):
    def test_exact_coverage_and_no_redundant_terminal_window(self):
        for length in (0, 1, 504, 505, 506, 946, 947, 16503):
            runs = spans(length, 505, 64)
            self.assertEqual(runs[0][0], 0)
            self.assertEqual(runs[-1][1], length)
            self.assertEqual(set(range(length)), {i for a, b in runs for i in range(a,b)})
            self.assertTrue(all(b-a <= 505 for a,b in runs))
            for (_, b), (a, _) in zip(runs, runs[1:]):
                self.assertEqual(b-a, 64)
        self.assertEqual(spans(946,505,64), [(0,505),(441,946)])

    def test_window_prefix_specials_and_head_parity(self):
        prefix = [10,11]
        body = list(range(100, 1200))
        full = [1,*prefix,*body,2]
        windows = window_ids(full, prefix, 1, 2)
        self.assertEqual(windows[0], full[:511]+[2])
        self.assertTrue(all(w[:3]==[1,*prefix] and w[-1]==2 and len(w)<=512 for w in windows))
        self.assertEqual(windows[-1][-2], body[-1])
        with self.assertRaises(ValueError):
            window_ids(full, [12], 1, 2)

    def test_rank_groups_before_topk_and_deterministic_ties(self):
        self.assertEqual(rank_sessions({4:[.9,.8],2:[.9],1:[.1,.95],3:[.4]}),[1,2,4,3])
        self.assertEqual(rank_sessions({7:[.3],8:[.2,.1,.4]}, ends_only=True),[8,7])
        self.assertEqual(rank_sessions({7:[.3],8:[.2,.99,.1]}, ends_only=True),[7,8])
        with self.assertRaises(ValueError):
            rank_sessions({1:[]})


if __name__ == '__main__':
    unittest.main()
