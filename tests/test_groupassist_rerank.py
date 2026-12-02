import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/028-groupassist-rerank'
sys.path.insert(0,str(P))
from rerank_probe import rerank, validate, rank_groups, profiles

class RerankTest(unittest.TestCase):
    def test_only_candidates_and_stable_tie(self):
        self.assertEqual(rerank([3,1,2],{1:0.1,2:0.9,3:0.9,4:2.0}),[3,2,1])
    def test_duplicate_identity(self):
        self.assertEqual(rank_groups([0,2,1],['a','a','b'],[4,5,6],1),[{4,5}])
    def test_vector_roster(self):
        p=profiles()['harrier06'];v=[1.0]+[0.0]*(p['dim']-1)
        self.assertEqual(validate('harrier06',{'model':'harrier06','data':[{'index':0,'embedding':v}]},1),[v])
        with self.assertRaises(ValueError):validate('harrier06',{'model':'wrong','data':[]},1)
