import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'experiments/058-historical-continuation'))
from historical import freeze_historical, unpack, read_historical, publish, load, ref_key


def sample():
    groups=[];links={}
    for i,mid in enumerate(('m1',None,'m3')):
        ref={'session_id':'session','ordinal':i,'message_id':mid,'role':'assistant','search_class':'dialogue'}
        groups.append({'source':i,'text':'Original evidence '+str(i),'score':.5,'occurrence_count':1,'occurrences':[ref]})
        links[ref_key(ref)]={'artifact_sha256':'a'*64,'ledger_sha256':'b'*64,'canonical':'c'*64,
            'source_object_sha256':'d'*64,'message_id':mid,'source_message_id':mid,
            'role':'assistant','content_type':'text','search_class':'dialogue','size_bytes':100,
            'member_name':'optional/conversation-1.bin','capture_sequence':0,'page_position':i}
    return groups,links


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name);self.groups,self.links=sample()
        self.doc=freeze_historical(self.root,self.groups,self.links,route='dense',candidate_budget=3,page_size=1,binding='source',now=100)

    def test_persist_exact_link_roster_and_anonymous_occurrence(self):
        path=self.root/'snapshot.json';publish(path,self.doc)
        self.assertEqual(unpack(self.root,load(path)),self.links)
        self.assertNotIn(b'Original evidence',path.read_bytes())

    def test_missing_extra_and_mismatched_links(self):
        for links in ({}, {**self.links,('other',0,'x'):next(iter(self.links.values()))},
                      {**self.links,('session',1,None):dict(self.links[('session',1,None)],message_id='wrong')}):
            with self.assertRaises(ValueError):
                freeze_historical(self.root,self.groups,links,route='dense',candidate_budget=3,binding='source',now=100)

    def test_root_and_digest_bound_before_readback(self):
        with self.assertRaisesRegex(ValueError,'ROOT'):
            unpack(self.root/'other',self.doc)
        self.doc['source_links'][0]['link']['page_position']=99
        with self.assertRaisesRegex(ValueError,'INTEGRITY'):
            unpack(self.root,self.doc)

    def test_expiry_before_artifact_read(self):
        path=self.root/'snapshot.json';publish(path,self.doc)
        with patch('historical._existing_private_dir',return_value=self.root),patch('historical.historical_page') as read:
            with self.assertRaisesRegex(ValueError,'EXPIRED'):
                read_historical(self.root,path,None,now=1000)
            read.assert_not_called()

if __name__=='__main__':unittest.main()
