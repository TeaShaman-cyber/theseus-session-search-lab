import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/026-groupassist'
sys.path.insert(0,str(P))
from groupassist_probe import eligible, cjk_terms, mask, rank_bigrams, score, oracle_limit

class GroupAssistTest(unittest.TestCase):
    def test_cutoff_is_turn_not_index(self):
        rows=[[1,'speaker','first'],[4,'speaker','evidence'],[9,'speaker','future']]
        e=eligible(rows,9,[{'turn':4,'evidence_span':'evidence'}])
        self.assertEqual(e,([0,1],{1}))
        self.assertIsNone(eligible(rows,9,[{'turn':9,'evidence_span':'future'}]))
    def test_duplicate_and_nonliteral_rejected(self):
        self.assertIsNone(eligible([[1,'a','one'],[1,'b','one']],2,[{'turn':1,'evidence_span':'one'}]))
        self.assertIsNone(eligible([[1,'a','one']],2,[{'turn':1,'evidence_span':'two'}]))
    def test_chinese_bigrams(self):
        self.assertEqual(cjk_terms('苹果香蕉 ABC'),['苹果','果香','香蕉','abc'])
        self.assertEqual(cjk_terms('甲'),['甲'])
        self.assertEqual(cjk_terms('苹果，香蕉'),['苹果','香蕉'])
    def test_contact_mask_and_bigrams(self):
        self.assertNotIn('example.test',mask('contact a@example.test'))
        self.assertNotIn('example.test',mask('https://example.test/a'))
        ranks=rank_bigrams(['其他话题','苹果香蕉','水果苹果'], '苹果香蕉')
        self.assertEqual(ranks[0],1)
    def test_score_distinct_source_identity(self):
        self.assertEqual(score([{1,2},{3}],{1,2,4}),dict(hits=2,required=3,complete=0,no_hits=0,groups=2))

    def test_oracle_counts_distinct_text_groups_not_occurrences(self):
        self.assertEqual(oracle_limit(['a','a','b','c','d','e','f'],list(range(7)),set(range(7))),dict(max_hits=6,complete_possible=0))
