import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/031-rumba-context'
sys.path.insert(0,str(P))
from context_probe import choose, batch_plan, paired_update
from collections import Counter

class ContextTest(unittest.TestCase):
    def test_fixed_selection(self):
        a=choose(85,8)
        self.assertEqual(len(a),8)
        self.assertEqual(len(set(a)),8)
        self.assertEqual(a,choose(85,8))
        self.assertTrue(all(0<=i<85 for i in a))
    def test_batch_plan_bounds(self):
        lengths=[10,512,2048,1024,30,2000,511]
        batches=batch_plan(lengths)
        self.assertEqual(sorted(i for b in batches for i in b),list(range(len(lengths))))
        for b in batches:
            self.assertLessEqual(len(b)*max(lengths[i] for i in b),4096)
            self.assertLessEqual(len(b)*max(lengths[i] for i in b)**2,4194304)
    def test_paired_metrics(self):
        out=Counter();paired_update(out,{'hits':1,'complete':0},{'hits':2,'complete':1});paired_update(out,{'hits':2,'complete':1},{'hits':1,'complete':0})
        self.assertEqual(out,{'hits_gain':1,'hits_loss':1,'complete_gain':1,'complete_loss':1})
