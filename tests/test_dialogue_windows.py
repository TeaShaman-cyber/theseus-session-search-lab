import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/029-dialogue-windows'
sys.path.insert(0,str(P))
from window_probe import units, pack, metrics

class WindowTest(unittest.TestCase):
    def test_partition_preserves_positions(self):
        rows=[(0,'a','A'),(2,'b','B'),(7,'c','C')]
        self.assertEqual(units(rows,2,2),[((0,2),'A\nB'),((7,),'C')])
    def test_whole_window_budget_and_duplicates(self):
        rows={0:'甲',1:'乙',2:'c',3:'d'}
        blocks=[((0,1),'x'),((1,2),'y'),((3,),'z')]
        self.assertEqual(pack([0,1,2],blocks,rows,3,7),{0,1,2})
        self.assertEqual(pack([0,1,2],blocks,rows,1,3),{3})
    def test_source_metrics(self):
        self.assertEqual(metrics({1,2},{2,3},{1:'a',2:'甲',3:'b'}),dict(hits=1,required=2,complete=0,no_hits=0,messages=2,text_bytes=4,queries=1))
