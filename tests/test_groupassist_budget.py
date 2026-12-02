import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/027-groupassist-budget'
sys.path.insert(0,str(P))
from budget_probe import grouped_budget, ceiling, rank_lexical, compact_metrics

class BudgetTest(unittest.TestCase):
    def test_occurrence_budget_and_distinct_text(self):
        self.assertEqual(grouped_budget([0,1,2,3],['a','a','b','c'],[4,5,6,7],2),[{4,5},{6}])
    def test_ceiling(self):
        self.assertEqual(ceiling(['a','a','b'],[4,5,6],{4,5,6},1),{'max_hits':2,'complete_possible':0})
    def test_budget_and_stable_ranking(self):
        self.assertEqual(rank_lexical(['苹果香蕉','苹果香蕉','其他'],'苹果香蕉',True,2)[:2],[0,1])
    def test_score_occurrences_and_bytes(self):
        self.assertEqual(compact_metrics([{0,1}],{1,2},{0:'苹果',1:'苹果',2:'梨'}),dict(hits=1,required=2,complete=0,no_hits=0,groups=1,text_bytes=6,queries=1))
    def test_rrf_stable_and_bounded(self):
        from budget_probe import rrf
        self.assertEqual(rrf([1,3,2],[1,2,4],5),[1,2,3,4])
        self.assertEqual(rrf([0,1],[1,2],1),[1])
