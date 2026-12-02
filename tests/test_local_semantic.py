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
