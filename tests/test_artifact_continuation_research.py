import pathlib
import sys
import unittest
from types import SimpleNamespace as Record

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'experiments/057-artifact-continuation'))
from artifact_match import match_message


class ArtifactMatchTest(unittest.TestCase):
    def setUp(self):
        self.link={'message_id':'a','canonical':'digest','role':'assistant','content_type':'text',
                   'search_class':'dialogue','member_name':'page','capture_sequence':0,
                   'page_position':3,'source_object_sha256':'object'}
        source=Record(member_name='page',capture_sequence=0,page_position=3,source_object_sha256='object')
        self.msg=Record(message_id='a',canonical_message_sha256='digest',role='assistant',
                        content_type='text',search_class='dialogue',sources=(source,),text='original')

    def test_exact_source_link(self):
        self.assertEqual(match_message([self.msg],self.link),'original')

    def test_wrong_source_and_canonical_identity(self):
        for field in ('member_name','page_position','source_object_sha256','canonical','message_id','role','search_class'):
            with self.subTest(field=field):
                self.assertIsNone(match_message([self.msg],dict(self.link,**{field:'wrong'})))

    def test_ambiguous_match_rejected(self):
        with self.assertRaisesRegex(ValueError,'AMBIGUOUS_SOURCE_LINK'):
            match_message([self.msg,self.msg],self.link)

if __name__=='__main__':unittest.main()
