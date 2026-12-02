import hashlib
import json
import math
import sqlite3
import tempfile
import unittest
from pathlib import Path

from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.corpus_store import ingest_artifact
from session_search.qdrant_index import QdrantIndex
from session_search.semantic_generation import capture_generation, qualify_generation
from session_search.local_semantic import RECIPE
from test_corpus_store import _write_capture, _message
from test_qdrant_index import FakeCollection, basis


def key(text):
    return hashlib.sha256(text.encode()).hexdigest()


class SemanticGenerationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.corpus = self.root / 'corpus'
        self.calls = []
        self.dimensions = {}

    def ingest(self, filename, session_id, texts, *, title=None):
        messages = [
            _message(f'{session_id}-m{i}', text, float(i + 1), role='user' if i % 2 == 0 else 'assistant')
            for i, text in enumerate(texts)
        ]
        source = _write_capture(
            self.root / filename,
            session_id,
            messages,
            title=title or session_id,
        )
        ingest_artifact(source, self.corpus)
        return source

    def vector(self, text):
        if text not in self.dimensions:
            self.dimensions[text] = len(self.dimensions)
        return basis(self.dimensions[text])

    def encode(self, request, *, traceparent=None):
        self.calls.append((request, traceparent))
        self.assertEqual(request['recipe'], RECIPE)
        self.assertEqual(request['kind'], 'document')
        return {'recipe': RECIPE, 'vectors': [self.vector(text) for text in request['texts']]}

    def index(self):
        transport = FakeCollection()
        index = QdrantIndex(
            transport,
            NoOpTracerProvider().get_tracer('test'),
            NoOpMeterProvider().get_meter('test'),
        )
        return index, transport

    def test_capture_is_stable_and_receipt_contains_no_text_or_row_ids(self):
        self.ingest('one.zip', 'session-a', ['same synthetic text', 'same synthetic text'])
        first = capture_generation(self.corpus)
        second = capture_generation(self.corpus)
        self.assertEqual(first, second)
        self.assertEqual(first.occurrences, 2)
        self.assertEqual(first.keys, (key('same synthetic text'),))
        self.assertEqual(first.texts, ('same synthetic text',))
        self.assertRegex(first.generation, r'^[0-9a-f]{64}$')
        receipt = first.receipt()
        self.assertEqual(receipt['status'], 'CAPTURED')
        self.assertEqual(receipt['distinct'], 1)
        self.assertEqual(receipt['verification_level'], 'projection_consistency')
        self.assertEqual(receipt['currentness'], 'UNKNOWN_WITHOUT_SOURCE_WATERMARK')
        public = json.dumps(receipt, sort_keys=True)
        self.assertNotIn('same synthetic text', public)
        self.assertNotIn(str(self.root), public)
        self.assertNotIn('row_id', public)

    def test_refresh_reuses_vectors_replay_is_noop_and_matches_fresh_build(self):
        self.ingest('one.zip', 'session-a', ['a', 'b'])
        shared, _ = self.index()
        first = qualify_generation(self.corpus, shared, self.encode, batch_size=1)
        self.assertEqual((first['occurrences'], first['distinct'], first['encoded'], first['reused']), (2, 2, 2, 0))
        first_generation = first['generation']

        self.ingest('two.zip', 'session-b', ['b', 'c'])
        second = qualify_generation(self.corpus, shared, self.encode, batch_size=2)
        self.assertEqual((second['occurrences'], second['distinct'], second['encoded'], second['reused']), (4, 3, 1, 2))
        self.assertNotEqual(second['generation'], first_generation)
        self.assertEqual(shared.members(first_generation), sorted([key('a'), key('b')]))
        self.assertEqual(shared.members(second['generation']), sorted([key('a'), key('b'), key('c')]))

        replay = qualify_generation(self.corpus, shared, self.encode, batch_size=1)
        self.assertEqual(replay['generation'], second['generation'])
        self.assertEqual((replay['encoded'], replay['reused']), (0, 3))

        fresh, _ = self.index()
        fresh_receipt = qualify_generation(self.corpus, fresh, self.encode, batch_size=1)
        self.assertEqual(fresh_receipt['generation'], second['generation'])
        self.assertEqual((fresh_receipt['encoded'], fresh_receipt['reused']), (3, 0))
        self.assertEqual(fresh.members(second['generation']), shared.members(second['generation']))
        query = [0.0] * 384
        query[self.dimensions['a']] = 0.8
        query[self.dimensions['b']] = 0.5
        query[self.dimensions['c']] = math.sqrt(0.11)
        shared_rank = shared.search(query, second['generation'], limit=3)
        fresh_rank = fresh.search(query, second['generation'], limit=3)
        self.assertEqual(shared_rank, fresh_rank)

    def test_session_projection_metadata_changes_generation_without_changing_content_roster(self):
        self.ingest('one.zip', 'session-a', ['same'])
        first = capture_generation(self.corpus)
        with sqlite3.connect(self.corpus / 'corpus.sqlite3') as db:
            db.execute(
                "UPDATE sessions SET title=?, coverage_state=?, coverage_reason=? WHERE session_id=?",
                ('remapped title', 'PARTIAL', 'synthetic remap', 'session-a'),
            )
            db.commit()
        second = capture_generation(self.corpus)
        self.assertEqual(second.accepted_set_sha256, first.accepted_set_sha256)
        self.assertEqual(second.content_sha256, first.content_sha256)
        self.assertEqual(second.keys, first.keys)
        self.assertNotEqual(second.occurrence_sha256, first.occurrence_sha256)
        self.assertNotEqual(second.generation, first.generation)

    def test_session_remap_qualifies_new_generation_with_full_vector_reuse(self):
        self.ingest('one.zip', 'session-a', ['alpha', 'beta'])
        index, _ = self.index()
        first = qualify_generation(self.corpus, index, self.encode, batch_size=1)
        calls = len(self.calls)

        with sqlite3.connect(self.corpus / 'corpus.sqlite3') as db:
            db.execute(
                "UPDATE sessions SET title=?, coverage_state=?, coverage_reason=? WHERE session_id=?",
                ('remapped title', 'PARTIAL', 'synthetic remap', 'session-a'),
            )
            db.commit()

        second = qualify_generation(self.corpus, index, self.encode, batch_size=2)
        self.assertNotEqual(second['generation'], first['generation'])
        self.assertEqual((second['encoded'], second['reused']), (0, 2))
        self.assertEqual(len(self.calls), calls)
        self.assertEqual(
            index.members(first['generation']),
            index.members(second['generation']),
        )

    def test_source_change_during_encoding_never_reports_ready_and_replay_reuses_work(self):
        self.ingest('one.zip', 'session-a', ['a', 'b'])
        index, _ = self.index()
        before = capture_generation(self.corpus)
        changed = False

        def changing_encode(request, *, traceparent=None):
            nonlocal changed
            response = self.encode(request, traceparent=traceparent)
            if not changed:
                changed = True
                self.ingest('two.zip', 'session-b', ['c'])
            return response

        with self.assertRaisesRegex(ValueError, 'SOURCE_CHANGED'):
            qualify_generation(self.corpus, index, changing_encode, batch_size=1)
        self.assertEqual(index.members(before.generation), sorted(before.keys))

        recovered = qualify_generation(self.corpus, index, self.encode, batch_size=2)
        self.assertEqual(recovered['status'], 'READY')
        self.assertEqual((recovered['encoded'], recovered['reused']), (1, 2))
        self.assertEqual(recovered['occurrences'], 3)
        self.assertEqual(recovered['distinct'], 3)

    def test_whitespace_only_message_is_not_semantic_eligible(self):
        self.ingest('one.zip', 'session-a', ['   ', 'kept'])
        plan = capture_generation(self.corpus)
        self.assertEqual(plan.occurrences, 1)
        self.assertEqual(plan.keys, (key('kept'),))
        self.assertEqual(plan.texts, ('kept',))

    def test_extra_stale_generation_membership_prevents_ready(self):
        self.ingest('one.zip', 'session-a', ['a', 'b'])
        plan = capture_generation(self.corpus)
        index, _ = self.index()
        stale = key('stale content')
        index.store({stale: self.vector('stale content')})
        index.attach([stale], plan.generation)
        with self.assertRaisesRegex(ValueError, 'MEMBERSHIP_MISMATCH'):
            qualify_generation(self.corpus, index, self.encode)
        self.assertIn(stale, index.members(plan.generation))

    def test_new_accepted_artifact_with_same_semantic_text_gets_new_generation_without_reencoding(self):
        first_source = self.ingest('one.zip', 'session-a', ['same'])
        index, _ = self.index()
        first = qualify_generation(self.corpus, index, self.encode)
        calls = len(self.calls)

        # Same canonical message, distinct accepted artifact due capture title.
        second_source = _write_capture(
            self.root / 'two.zip',
            'session-a',
            [_message('session-a-m0', 'same', 1.0, role='user')],
            title='different capture title',
        )
        self.assertNotEqual(hashlib.sha256(first_source.read_bytes()).hexdigest(), hashlib.sha256(second_source.read_bytes()).hexdigest())
        ingest_artifact(second_source, self.corpus)
        second = qualify_generation(self.corpus, index, self.encode)
        self.assertNotEqual(first['generation'], second['generation'])
        self.assertEqual((second['encoded'], second['reused']), (0, 1))
        self.assertEqual(len(self.calls), calls)
        self.assertEqual(index.members(first['generation']), index.members(second['generation']))
