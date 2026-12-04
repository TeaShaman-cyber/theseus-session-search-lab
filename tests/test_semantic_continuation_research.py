import pathlib
import sys
import unittest

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'experiments/055-semantic-continuation'))
from continuation import capture, page


def group(i, text=None, count=1):
    return {'source':i,'text':str(i) if text is None else text,'occurrence_count':count,
            'occurrences':[{'session':str(j),'ordinal':i} for j in range(count)]}


class ContinuationTests(unittest.TestCase):
    def test_complete_replay_and_independent_budgets(self):
        groups=[group(i,count=2) for i in range(13)]
        snap=capture(groups,route='dense',candidate_budget=13,page_size=5,max_bytes=16384,max_occurrences=6)
        seen=[]; cursor=None
        while True:
            p=page(snap,cursor)
            self.assertEqual(p,page(snap,cursor))
            self.assertEqual(p['coverage'],'BOUNDED_CANDIDATES_ONLY')
            self.assertEqual(p['currentness'],'NOT_RECHECKED')
            self.assertLessEqual(len(p['groups']),5)
            self.assertLessEqual(sum(g['occurrence_count'] for g in p['groups']),6)
            seen.extend(p['groups'])
            cursor=p['next_cursor']
            if cursor is None:
                self.assertTrue(p['exhausted'])
                break
        self.assertEqual(seen,groups)

    def test_freeze_and_cross_snapshot_cursor(self):
        groups=[group(i) for i in range(3)]
        a=capture(groups,route='dense',candidate_budget=3,page_size=1)
        cursor=page(a)['next_cursor']
        groups[1]['text']='changed'
        self.assertEqual(page(a,cursor)['groups'][0]['text'],'1')
        b=capture(groups,route='lexical',candidate_budget=3,page_size=1)
        with self.assertRaisesRegex(ValueError,'CURSOR'):
            page(b,cursor)
        with self.assertRaisesRegex(ValueError,'CURSOR'):
            page(a,cursor+'x')

    def test_query_generation_binding(self):
        groups=[group(i) for i in range(3)]
        a=capture(groups,route='dense',candidate_budget=3,page_size=1,binding='query-one')
        b=capture(groups,route='dense',candidate_budget=3,page_size=1,binding='query-two')
        with self.assertRaisesRegex(ValueError,'CURSOR'):
            page(b,page(a)['next_cursor'])

    def test_oversized_group_never_skipped(self):
        s=capture([group(0),group(1,'x'*2000),group(2)],route='dense',candidate_budget=3,page_size=5,max_bytes=200)
        a=page(s)
        self.assertEqual([g['source'] for g in a['groups']],[0])
        b=page(s,a['next_cursor'])
        self.assertEqual(b['status'],'BLOCKED_GROUP_BUDGET')
        self.assertEqual(b['offset'],1)
        self.assertFalse(b['exhausted'])
        self.assertIsNone(b['next_cursor'])

    def test_empty_and_invalid_rosters(self):
        self.assertTrue(page(capture([],route='dense',candidate_budget=50))['exhausted'])
        for groups,budget in (([group(1),group(1)],2),([group(1)],0),([dict(group(1),occurrence_count=4)],1)):
            with self.assertRaises(ValueError):
                capture(groups,route='dense',candidate_budget=budget)

if __name__=='__main__':
    unittest.main()
