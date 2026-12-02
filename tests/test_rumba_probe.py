import pathlib
import sys
import unittest
P=pathlib.Path(__file__).resolve().parents[1]/'experiments/030-rumba'
sys.path.insert(0,str(P))
from rumba_probe import evidence, available, score, bm25, fuse

class RumbaTest(unittest.TestCase):
    def test_evidence_session_mapping(self):
        self.assertEqual(evidence(['D1','d3','D1']),{1,3})
        with self.assertRaises(ValueError):evidence(['D1:2'])
    def test_strict_cutoff(self):
        self.assertEqual(available({1:'2025-01-01T00:00:00Z',2:'2025-01-02T00:00:00Z',3:'2025-01-03T00:00:00Z'},'2025-01-02T00:00:00Z'),{1})
    def test_complete_and_source_budget(self):
        self.assertEqual(score([2,1],{1,3},{1:'abc',2:'я',3:'z'},2),dict(hits=1,required=2,complete=0,no_hits=0,sessions=2,source_bytes=5,queries=1))
    def test_bm25_filters_before_limit(self):
        self.assertEqual(bm25({1:'apple',2:'apple apple',3:'banana'},'apple',{1,3}),[1])
    def test_bilingual_union(self):
        self.assertEqual(fuse([3,1],[1,2]),[1,3,2])
    def test_accumulation_keeps_strata_separate(self):
        from collections import Counter, defaultdict
        from rumba_probe import accumulate
        totals=defaultdict(lambda:defaultdict(lambda:defaultdict(Counter)))
        q=dict(gold={1},valid={1,2},scope='single',temporal='atemporal')
        accumulate(totals,[1,2],q,{1:'abc',2:'def'},'ru_ru')
        for g in ('all','single','atemporal'):
            self.assertEqual(totals['ru_ru'][g]['1']['complete'],1)
        with self.assertRaises(ValueError):accumulate(totals,[3],q,{1:'a',3:'b'},'ru_ru')
    def test_reference_tokenization_preserves_special_tokens(self):
        from rumba_probe import reference_batch
        def reference(texts,*,truncation,**kwargs):
            if truncation:
                self.assertEqual(kwargs['max_length'],512)
                return {'input_ids':[[101,9,102],[101]+[7]*510+[102]],'attention_mask':[[1]*3,[1]*512]}
            return {'input_ids':[[101,9,102],[101]+[7]*600+[102]]}
        enc,truncated=reference_batch(reference,['short','long'])
        self.assertEqual(truncated,1)
        self.assertEqual(enc[1][0][-1],102)
        self.assertEqual(len(enc[1][0]),512)
    def test_stemming_uses_same_base_tokenization(self):
        from stemming_probe import stem_text
        class Stub:
            def stemWords(self,words):
                self.words=words
                return ['result','api-v2']
        stemmer=Stub()
        self.assertEqual(stem_text(stemmer,'Результаты API-v2!'),'result api-v2')
        self.assertEqual(stemmer.words,['результаты','api-v2'])
