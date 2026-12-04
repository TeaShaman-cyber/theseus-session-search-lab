import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'experiments/056-compact-continuation'))
from compact import freeze, read_page, publish, load


def group(i,text,count=1):
    return {'source':i,'score':0.5,'text':text,'occurrence_count':count,
            'occurrences':[{'session_id':str(j),'ordinal':i,'message_id':str(i)} for j in range(count)]}


class CompactTests(unittest.TestCase):
    def setUp(self):
        self.groups=[group(i,'Чай 🍵 '+str(i),2) for i in range(7)]
        self.doc=freeze(self.groups,route='dense',candidate_budget=7,page_size=3,binding='source-a',now=100)
        self.read=lambda ref:self.groups[ref['ordinal']]['text']

    def test_exact_reconstruction_replay_and_privacy(self):
        self.assertNotIn('Чай',json.dumps(self.doc,ensure_ascii=False))
        seen=[]; cursor=None
        while True:
            p=read_page(self.doc,cursor,self.read,now=101)
            self.assertEqual(p,read_page(self.doc,cursor,self.read,now=101))
            seen.extend(p['groups']);cursor=p['next_cursor']
            if cursor is None:break
        self.assertEqual(seen,self.groups)

    def test_expiry_and_changed_source(self):
        with self.assertRaisesRegex(ValueError,'EXPIRED'):
            read_page(self.doc,None,self.read,now=1000)
        with self.assertRaisesRegex(ValueError,'SOURCE_CHANGED'):
            read_page(self.doc,None,lambda _: 'different',now=101)

    def test_blocked_group_and_cursor(self):
        s=freeze([group(0,'x'*2000),group(1,'ok')],route='dense',candidate_budget=2,max_bytes=200,binding='a',now=100)
        p=read_page(s,None,lambda _:self.fail('should not read oversized text'),now=101)
        self.assertEqual(p['status'],'BLOCKED_GROUP_BUDGET');self.assertFalse(p['exhausted'])
        self.assertEqual(p['blocked_reference']['ordinal'],0)
        with self.assertRaisesRegex(ValueError,'CURSOR'):
            read_page(self.doc,'v1.'+'0'*64+'.3',self.read,now=101)

    def test_private_atomic_file_and_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'snapshot.json';publish(p,self.doc)
            self.assertEqual(load(p),self.doc)
            self.assertEqual(p.stat().st_mode&0o777,0o600)
            with self.assertRaises(FileExistsError):publish(p,self.doc)
            p.chmod(0o644)
            with self.assertRaisesRegex(ValueError,'PRIVATE'):load(p)
            p.chmod(0o600);p.write_bytes(p.read_bytes().replace(b'source-a',b'source-b'))
            with self.assertRaisesRegex(ValueError,'INTEGRITY'):load(p)

if __name__=='__main__':unittest.main()
