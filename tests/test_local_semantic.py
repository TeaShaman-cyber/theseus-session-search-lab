import pathlib
import sqlite3
import tempfile
import unittest

from session_search.corpus_store import ingest_artifact
from session_search.local_semantic import build, retrieve, vector_blob, RECIPE
from tests.test_corpus_store import _message, _write_capture


class FakeEncoder:
    def __init__(self):
        self.documents = []

    def encode(self, texts, *, query):
        if not query:
            self.documents.extend(texts)
        return [[1.0, 0.0] + [0.0] * 382 if 'apple' in t else
                [0.0, 1.0] + [0.0] * 382 for t in texts]


class LocalSemanticTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.corpus = self.root / 'corpus'
        self.index = self.root / 'index.sqlite3'
        for name, text in [('a', 'apple'), ('b', 'apple'), ('c', 'banana')]:
            capture = _write_capture(self.root / (name + '.zip'), 'session-' + name,
                                     [_message(name, text, 1.0, role='user')], complete=True, title=name)
            ingest_artifact(capture, self.corpus)
        self.encoder = FakeEncoder()

    def test_exact_text_dedup_and_all_occurrences(self):
        receipt = build(self.corpus, self.index, self.encoder, max_texts=10)
        self.assertEqual(receipt['coverage'], 'COMPLETE_PROJECTION')
        self.assertEqual(sorted(self.encoder.documents), ['apple', 'banana'])
        result = retrieve(self.corpus, self.index, self.encoder, 'apple', limit=1)
        self.assertEqual(result['evidence_status'], 'UNADJUDICATED')
        self.assertEqual(result['groups'][0]['text'], 'apple')
        self.assertEqual({o['message_id'] for o in result['groups'][0]['occurrences']}, {'a', 'b'})

    def test_partial_coverage_is_not_absence(self):
        receipt = build(self.corpus, self.index, self.encoder, max_texts=1)
        self.assertEqual(receipt['coverage'], 'PARTIAL')
        result = retrieve(self.corpus, self.index, self.encoder, 'unrelated', limit=5)
        self.assertEqual(result['coverage'], 'PARTIAL')
        self.assertEqual(result['evidence_status'], 'UNADJUDICATED')
        self.assertEqual(len(result['groups']), 1)

    def test_stale_source_rejected(self):
        build(self.corpus, self.index, self.encoder, max_texts=10)
        capture = _write_capture(self.root / 'd.zip', 'session-d', [_message('d','new',2.0)], complete=True, title='d')
        ingest_artifact(capture, self.corpus)
        with self.assertRaisesRegex(ValueError, 'SOURCE_MISMATCH'):
            retrieve(self.corpus, self.index, self.encoder, 'apple')

    def test_scope_and_no_clobber(self):
        build(self.corpus, self.index, self.encoder, max_texts=10, session_id='session-a')
        result = retrieve(self.corpus, self.index, self.encoder, 'apple')
        self.assertEqual([o['message_id'] for o in result['groups'][0]['occurrences']], ['a'])
        before = self.index.read_bytes()
        with self.assertRaisesRegex(ValueError, 'INDEX_EXISTS'):
            build(self.corpus, self.index, self.encoder, max_texts=10)
        self.assertEqual(self.index.read_bytes(), before)

    def test_invalid_vectors_and_failed_build_leave_no_index(self):
        for v in ([0.0]*384, [float('nan')]*384, [1.0]):
            with self.assertRaises(ValueError):
                vector_blob(v)
        self.encoder.encode = lambda texts, query: [[0.0]*384 for _ in texts]
        with self.assertRaises(ValueError):
            build(self.corpus, self.index, self.encoder, max_texts=10)
        self.assertFalse(self.index.exists())

    def test_recipe_and_vector_corruption_rejected(self):
        build(self.corpus, self.index, self.encoder, max_texts=10)
        with sqlite3.connect(self.index) as db:
            db.execute("update meta set value='wrong' where key='recipe'")
        with self.assertRaisesRegex(ValueError, 'RECIPE_MISMATCH'):
            retrieve(self.corpus, self.index, self.encoder, 'apple')
        with sqlite3.connect(self.index) as db:
            db.execute("update meta set value=? where key='recipe'", (RECIPE,))
            db.execute('update vectors set vector=zeroblob(1536)')
        with self.assertRaises(ValueError):
            retrieve(self.corpus, self.index, self.encoder, 'apple')

    def test_source_journal_blocks_build(self):
        (self.corpus / 'corpus.sqlite3-wal').touch()
        with self.assertRaisesRegex(ValueError, 'SOURCE_NOT_QUIESCENT'):
            build(self.corpus, self.index, self.encoder, max_texts=10)
        self.assertFalse(self.index.exists())

    def test_source_mutation_during_encoding_is_not_published(self):
        original = self.encoder.encode
        def mutate(texts, *, query):
            capture = _write_capture(self.root / 'new.zip', 'session-new', [_message('new','new',2.0)], title='new')
            ingest_artifact(capture, self.corpus)
            return original(texts, query=query)
        self.encoder.encode = mutate
        with self.assertRaisesRegex(ValueError, 'SOURCE_CHANGED'):
            build(self.corpus, self.index, self.encoder, max_texts=10)
        self.assertFalse(self.index.exists())

    def test_multiple_groups_preserve_rank_and_provenance(self):
        build(self.corpus, self.index, self.encoder, max_texts=10)
        result = retrieve(self.corpus, self.index, self.encoder, 'banana', limit=2)
        self.assertEqual([g['text'] for g in result['groups']], ['banana','apple'])
        self.assertEqual([g['occurrence_count'] for g in result['groups']], [1,2])

    def test_reject_index_inside_source_corpus(self):
        with self.assertRaisesRegex(ValueError, 'INDEX_INSIDE_SOURCE'):
            build(self.corpus, self.corpus/'sidecar.sqlite3', self.encoder, max_texts=10)

    def test_model_roster_rejects_unexpected_files(self):
        from session_search.local_user2 import verify_model
        with self.assertRaisesRegex(ValueError, 'MODEL_FILE_ROSTER'):
            verify_model(self.root)

    def test_symlink_source_journal_is_rejected(self):
        source = self.corpus/'corpus.sqlite3'
        target = self.root/'target.sqlite3'
        source.rename(target)
        source.symlink_to(target)
        (self.root/'target.sqlite3-wal').touch()
        with self.assertRaisesRegex(ValueError, 'SOURCE_NOT_QUIESCENT'):
            build(self.corpus, self.index, self.encoder, max_texts=10)
        self.assertFalse(self.index.exists())

    def test_runtime_tokenizer_pin(self):
        from session_search.local_user2 import verify_runtime
        verify_runtime('2.8.0+cpu','4.57.1','0.22.1')
        with self.assertRaisesRegex(ValueError,'MODEL_RUNTIME_MISMATCH'):
            verify_runtime('2.8.0+cpu','4.57.1','0.22.2')

    def test_index_name_is_not_a_path(self):
        from session_search.local_semantic import index_name
        self.assertEqual(index_name('test.sqlite3'),'test.sqlite3')
        for name in ('../test.sqlite3','/tmp/test.sqlite3','a/b.sqlite3','a\\b.sqlite3','..'):
            with self.assertRaises(ValueError):
                index_name(name)

    def test_cli_build_search_and_invalid_name(self):
        import contextlib
        import io
        import json
        import os
        from unittest.mock import patch
        from session_search.local_semantic import main
        model = self.root/'model'; model.mkdir()
        env = dict(SESSION_SEARCH_LOCAL_CORPUS=str(self.corpus), SESSION_SEARCH_LOCAL_MODEL=str(model), SESSION_SEARCH_LOCAL_INDEX_DIR=str(self.root))
        with patch.dict(os.environ,env), patch('session_search.local_user2.User2Encoder',return_value=self.encoder):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(['--index','index.sqlite3','build','--max-texts','10']),0)
            self.assertEqual(json.loads(out.getvalue())['indexed_texts'],2)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(['--index','index.sqlite3','search','apple','--limit','1']),0)
            self.assertEqual(json.loads(out.getvalue())['groups'][0]['occurrence_count'],2)
            with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as exc:
                main(['--index','../index.sqlite3','search','private query'])
            self.assertEqual(exc.exception.code,1)
            self.assertNotIn('private query',err.getvalue())

    def test_roster_and_coverage_corruption(self):
        build(self.corpus,self.index,self.encoder,max_texts=10)
        with sqlite3.connect(self.index) as db:
            db.execute("update meta set value='PARTIAL' where key='coverage'")
        with self.assertRaisesRegex(ValueError,'INDEX_COVERAGE'):
            retrieve(self.corpus,self.index,self.encoder,'apple')
        with sqlite3.connect(self.index) as db:
            db.execute("update meta set value='COMPLETE_PROJECTION' where key='coverage'")
            db.execute('delete from vectors')
        with self.assertRaisesRegex(ValueError,'INDEX_ROSTER'):
            retrieve(self.corpus,self.index,self.encoder,'apple')

    def test_model_hashes_and_symlinks(self):
        import hashlib
        from unittest.mock import patch
        from session_search import local_user2 as model
        root=self.root/'model'; root.mkdir()
        names={n:b'fixture' for n in model.FILES}
        for n,data in {**names,'model.safetensors':b'weights'}.items():
            (root/n).write_bytes(data)
        with patch.object(model,'FILES',{n:hashlib.sha256(data).hexdigest() for n,data in names.items()}), patch.object(model,'WEIGHTS',hashlib.sha256(b'weights').hexdigest()):
            model.verify_model(root)
            (root/'model.safetensors').write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError,'MODEL_WEIGHTS_MISMATCH'):
                model.verify_model(root)
            (root/'config.json').write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError,'MODEL_CONFIG_MISMATCH'):
                model.verify_model(root)
            (root/'config.json').unlink(); (root/'config.json').symlink_to(root/'tokenizer.json')
            with self.assertRaisesRegex(ValueError,'MODEL_FILE_INVALID'):
                model.verify_model(root)

    def test_source_pointer_change_during_build_rejected(self):
        import shutil
        source=self.corpus/'corpus.sqlite3'; first=self.root/'first.sqlite3'; second=self.root/'second.sqlite3'
        source.rename(first); shutil.copyfile(first,second);source.symlink_to(first)
        original=self.encoder.encode
        def move(texts,*,query):
            source.unlink();source.symlink_to(second)
            return original(texts,query=query)
        self.encoder.encode=move
        with self.assertRaisesRegex(ValueError,'SOURCE_CHANGED'):
            build(self.corpus,self.index,self.encoder,max_texts=10)
        self.assertFalse(self.index.exists())

    def test_resume_reuses_verified_vectors_and_preserves_checkpoint(self):
        build(self.corpus,self.index,self.encoder,max_texts=1)
        before=self.index.read_bytes();self.encoder.documents.clear()
        successor=self.root/'next.sqlite3'
        receipt=build(self.corpus,successor,self.encoder,max_texts=2,resume_from=self.index)
        self.assertEqual(self.encoder.documents,['banana'])
        self.assertEqual(receipt['reused_texts'],1)
        self.assertEqual(receipt['coverage'],'COMPLETE_PROJECTION')
        self.assertEqual(self.index.read_bytes(),before)
        fresh=self.root/'fresh.sqlite3'
        build(self.corpus,fresh,self.encoder,max_texts=2)
        self.assertEqual(retrieve(self.corpus,successor,self.encoder,'apple',limit=2),retrieve(self.corpus,fresh,self.encoder,'apple',limit=2))

    def test_resume_rejects_bad_checkpoint_and_non_growth(self):
        build(self.corpus,self.index,self.encoder,max_texts=1)
        successor=self.root/'next.sqlite3'
        for cap,scope,code in [(1,None,'RESUME_LIMIT'),(2,'session-a','RESUME_SCOPE')]:
            with self.assertRaisesRegex(ValueError,code):
                build(self.corpus,successor,self.encoder,max_texts=cap,session_id=scope,resume_from=self.index)
            self.assertFalse(successor.exists())
        with sqlite3.connect(self.index) as db:
            db.execute('update vectors set vector=zeroblob(1536)')
        with self.assertRaisesRegex(ValueError,'VECTOR_DIGEST'):
            build(self.corpus,successor,self.encoder,max_texts=2,resume_from=self.index)
        self.assertFalse(successor.exists())

    def test_resume_rejects_changed_source(self):
        build(self.corpus,self.index,self.encoder,max_texts=1)
        capture=_write_capture(self.root/'d.zip','session-d',[_message('d','new',2.0)],title='d')
        ingest_artifact(capture,self.corpus)
        with self.assertRaisesRegex(ValueError,'SOURCE_MISMATCH'):
            build(self.corpus,self.root/'next.sqlite3',self.encoder,max_texts=3,resume_from=self.index)
        self.assertFalse((self.root/'next.sqlite3').exists())

    def test_resume_failure_keeps_checkpoint(self):
        build(self.corpus,self.index,self.encoder,max_texts=1)
        before=self.index.read_bytes()
        self.encoder.encode=lambda texts,query: [[0.0]*384 for _ in texts]
        successor=self.root/'next.sqlite3'
        with self.assertRaisesRegex(ValueError,'VECTOR_NORM'):
            build(self.corpus,successor,self.encoder,max_texts=2,resume_from=self.index)
        self.assertFalse(successor.exists());self.assertEqual(self.index.read_bytes(),before)

    def test_resume_complete_checkpoint_rejected(self):
        build(self.corpus,self.index,self.encoder,max_texts=2)
        with self.assertRaisesRegex(ValueError,'RESUME_COMPLETE'):
            build(self.corpus,self.root/'next.sqlite3',self.encoder,max_texts=3,resume_from=self.index)
        self.assertFalse((self.root/'next.sqlite3').exists())

    def test_cli_resume_from_filename(self):
        import contextlib
        import io
        import json
        import os
        from unittest.mock import patch
        from session_search.local_semantic import main
        model=self.root/'model';model.mkdir()
        env=dict(SESSION_SEARCH_LOCAL_CORPUS=str(self.corpus),SESSION_SEARCH_LOCAL_MODEL=str(model),SESSION_SEARCH_LOCAL_INDEX_DIR=str(self.root))
        build(self.corpus,self.index,self.encoder,max_texts=1)
        with patch.dict(os.environ,env),patch('session_search.local_user2.User2Encoder',return_value=self.encoder):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(['--index','next.sqlite3','build','--max-texts','2','--resume-from','index.sqlite3']),0)
            self.assertEqual(json.loads(out.getvalue())['reused_texts'],1)
            with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                main(['--index','bad.sqlite3','build','--max-texts','2','--resume-from','../index.sqlite3'])
        self.assertFalse((self.root/'bad.sqlite3').exists())
