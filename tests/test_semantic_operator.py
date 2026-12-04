import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import gc
import weakref
import tempfile
import traceback
import unittest
from unittest import mock

from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider

from session_search.corpus_store import ingest_artifact
from session_search.qdrant_index import QdrantIndex
from session_search.semantic_generation import capture_generation
from session_search.semantic_operator import (
    _execute_from_env,
    _private_dir,
    _publish_ready,
    _ready_record,
    _refresh_lock,
    capture_status,
    main,
    operator_refresh,
    operator_status,
    ready_receipt_path,
)
from test_corpus_store import _message, _write_capture
from test_qdrant_index import FakeCollection, basis


class SemanticOperatorTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.corpus = self.root / 'corpus'
        self.receipts = self.root / 'private-receipts'
        source = _write_capture(
            self.root / 'one.zip',
            'session-a',
            [
                _message('m1', 'alpha', 1.0, role='user'),
                _message('m2', 'beta', 2.0, role='assistant'),
                _message('m3', 'alpha', 3.0, role='user'),
            ],
            title='Synthetic',
        )
        ingest_artifact(source, self.corpus)
        self.transport = FakeCollection()
        self.index = QdrantIndex(
            self.transport,
            NoOpTracerProvider().get_tracer('test'),
            NoOpMeterProvider().get_meter('test'),
        )
        self.calls = []

    def encode(self, request, *, traceparent=None):
        self.calls.append(request)
        mapping = {'alpha': basis(0), 'beta': basis(1)}
        return {
            'recipe': request['recipe'],
            'vectors': [mapping[text] for text in request['texts']],
        }

    def test_opt_in_witness_reuses_one_capture_with_exact_result_parity(self):
        from session_search import semantic_generation as generation
        from session_search.semantic_operator import operator_search_batch

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        args = (self.corpus, self.receipts, self.index, self.encode, ['alpha', 'beta'])
        expected = operator_search_batch(*args)
        with mock.patch.object(generation, '_capture_generation_locked',
                               wraps=generation._capture_generation_locked) as capture:
            result = operator_search_batch(*args, byte_witness=True)
        self.assertEqual(result, expected)
        self.assertEqual(capture.call_count, 1)
        self.assertFalse((self.corpus / 'mutation.lock').exists())

    def test_opt_in_witness_physical_change_rechecks_full_plan(self):
        from session_search import semantic_generation as generation
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        args = (self.corpus, self.receipts, self.index, self.encode, 'alpha')
        expected = operator_search(*args)
        original = self.index.search

        def changed(*a, **kw):
            result = original(*a, **kw)
            with sqlite3.connect(self.corpus / 'corpus.sqlite3') as db:
                db.execute("PRAGMA user_version=1")
            return result

        with mock.patch.object(self.index, 'search', side_effect=changed), mock.patch.object(
                generation, '_capture_generation_locked', wraps=generation._capture_generation_locked) as capture:
            self.assertEqual(operator_search(*args, byte_witness=True), expected)
        self.assertEqual(capture.call_count, 2)

    def test_opt_in_witness_rejects_source_change_and_ledger_drift(self):
        from session_search.corpus_store import CorpusPaths
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        original = self.index.search
        paths = CorpusPaths.from_root(self.corpus)

        def changed(*a, **kw):
            result = original(*a, **kw)
            with sqlite3.connect(paths.db) as db:
                db.execute("UPDATE sessions SET title='Changed'")
            return result

        with mock.patch.object(self.index, 'search', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'SOURCE_CHANGED'):
                operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha',
                                byte_witness=True)
        self.assertFalse(paths.mutation_lock.exists())
        operator_refresh(self.corpus, self.receipts, self.index, self.encode)

        def ledger_changed(*a, **kw):
            result = original(*a, **kw)
            path = next(paths.accepted_ledger.glob('*.json'))
            entry = json.loads(path.read_bytes())
            entry['accepted_at'] = '2000-01-01T00:00:00Z'
            path.write_text(json.dumps(entry))
            return result

        with mock.patch.object(self.index, 'search', side_effect=ledger_changed):
            with self.assertRaisesRegex(ValueError, 'PROJECTION_NOT_CONSISTENT'):
                operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha',
                                byte_witness=True)
        self.assertFalse(paths.mutation_lock.exists())

    def test_opt_in_witness_unavailable_uses_full_comparison(self):
        from session_search import semantic_generation as generation
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        args = (self.corpus, self.receipts, self.index, self.encode, 'alpha')
        expected = operator_search(*args)
        with mock.patch.object(generation, 'source_identity',
                               side_effect=ValueError('SOURCE_NOT_QUIESCENT')), mock.patch.object(
                generation, '_capture_generation_locked', wraps=generation._capture_generation_locked) as capture:
            self.assertEqual(operator_search(*args, byte_witness=True), expected)
        self.assertEqual(capture.call_count, 2)

    def test_opt_in_witness_unbound_initial_capture_rechecks(self):
        from session_search import semantic_generation as generation
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        args = (self.corpus, self.receipts, self.index, self.encode, 'alpha')
        expected = operator_search(*args)
        with mock.patch.object(generation, '_optional_byte_witness', side_effect=['a', 'b']), mock.patch.object(
                generation, '_capture_generation_locked', wraps=generation._capture_generation_locked) as capture:
            self.assertEqual(operator_search(*args, byte_witness=True), expected)
        self.assertEqual(capture.call_count, 2)

    def test_opt_in_witness_cli_both_commands(self):
        from session_search import semantic_generation as generation
        from session_search.semantic_operator import operator_search, operator_search_batch

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        args = (self.corpus, self.receipts, self.index, self.encode)
        for command, raw, expected in (
            ('search', 'alpha', operator_search(*args, 'alpha')),
            ('search-batch', '["alpha","beta"]', operator_search_batch(*args, ['alpha', 'beta'])),
        ):
            stdout, stderr = io.StringIO(), io.StringIO()
            with self.subTest(command=command), mock.patch.dict(os.environ, {
                    'SESSION_SEARCH_SEMANTIC_RECEIPT_DIR': str(self.receipts),
                    'SESSION_SEARCH_EMBEDDING_MODE': 'local'}), mock.patch(
                    'session_search.semantic_operator._index_from_env', return_value=self.index), mock.patch(
                    'session_search.semantic_operator._execute_from_env', return_value=self.encode), mock.patch(
                    'sys.stdin', io.StringIO(raw)), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), mock.patch.object(
                    generation, '_capture_generation_locked', wraps=generation._capture_generation_locked) as capture:
                self.assertEqual(main(['--corpus', str(self.corpus), command, '--byte-witness']), 0)
            self.assertEqual(json.loads(stdout.getvalue()), expected)
            self.assertEqual(stderr.getvalue(), '')
            self.assertEqual(capture.call_count, 1)

    def test_batch_matches_independent_searches_with_single_verification_cycle(self):
        from session_search.semantic_operator import operator_search, operator_search_batch

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        expected = [operator_search(self.corpus, self.receipts, self.index, self.encode, q)
                    for q in ['alpha', 'beta', 'alpha']]
        self.transport.calls.clear()
        with mock.patch('session_search.semantic_operator.capture_generation', wraps=capture_generation) as capture:
            result = operator_search_batch(self.corpus, self.receipts, self.index, self.encode,
                                           ['alpha', 'beta', 'alpha'])
        self.assertEqual(result['results'], expected)
        self.assertEqual(result['query_count'], 3)
        self.assertEqual(capture.call_count, 1)
        self.assertEqual(sum(call[1] == '/points/scroll?consistency=all' for call in self.transport.calls), 1)
        self.assertEqual(sum(call[1] == '/points/query?consistency=all' for call in self.transport.calls), 3)

    def test_batch_rejects_all_invalid_inputs_before_inference(self):
        from session_search.semantic_operator import operator_search_batch

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        calls = len(self.calls)
        for queries in [[], ['alpha'] * 9, ['alpha', ' '], ['alpha', 7], 'alpha', ['x' * 8193]]:
            with self.subTest(queries=type(queries)), self.assertRaises(ValueError):
                operator_search_batch(self.corpus, self.receipts, self.index, self.encode, queries)
        self.assertEqual(len(self.calls), calls)

    def test_batch_budget_and_ready_guards_precede_inference(self):
        from session_search.semantic_operator import operator_search_batch

        with self.assertRaisesRegex(ValueError, 'READY_RECEIPT_MISSING'):
            operator_search_batch(self.corpus, self.receipts, self.index, self.encode, ['alpha', 'beta'])
        self.assertEqual(self.calls, [])
        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        calls = len(self.calls)
        with self.assertRaisesRegex(ValueError, 'BATCH_OUTPUT_LIMIT_INVALID'):
            operator_search_batch(self.corpus, self.receipts, self.index, self.encode,
                                  ['alpha', 'beta'], max_bytes=1048576)
        self.transport.points.pop(next(iter(self.transport.points)))
        with self.assertRaisesRegex(ValueError, 'MEMBERSHIP_MISMATCH'):
            operator_search_batch(self.corpus, self.receipts, self.index, self.encode, ['alpha', 'beta'])
        self.assertEqual(len(self.calls), calls)

    def test_batch_empty_projection_and_truncated_results_keep_query_slots(self):
        from session_search.semantic_operator import operator_search_batch

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        result = operator_search_batch(self.corpus, self.receipts, self.index, self.encode,
                                       ['alpha', 'beta'], limit=1, max_occurrences=1)
        self.assertEqual([r['status'] for r in result['results']], ['TRUNCATED', 'FOUND'])
        corpus = self.root / 'empty-batch-corpus'
        source = _write_capture(self.root / 'blank-batch.zip', 'empty-session',
                                [_message('blank', '   ', 1.0, role='user')], title='Synthetic empty')
        ingest_artifact(source, corpus)
        operator_refresh(corpus, self.receipts, self.index, self.encode)
        before = len(self.calls)
        empty = operator_search_batch(corpus, self.receipts, self.index, self.encode, ['alpha', 'beta'])
        self.assertEqual([r['status'] for r in empty['results']], ['NO_SIGNAL', 'NO_SIGNAL'])
        self.assertEqual(len(self.calls), before)
        self.assertTrue(all(r['evidence_status'] == 'UNADJUDICATED' for r in empty['results']))

    def test_batch_cli_json_and_failure_emit_no_partial_stdout(self):
        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        for raw, mode, fail, expected_error in [
            ('["alpha","beta"]', 'local', False, None),
            ('["alpha","beta"]', 'local', True, 'SYNTHETIC_FAILURE'),
            ('["alpha","beta"]', 'http', False, 'SEARCH_LOCAL_MODE_REQUIRED'),
            ('["alpha",', 'local', False, 'QUERY_BATCH_JSON'),
            ('{"alpha":"beta"}', 'local', False, 'QUERY_BATCH_SIZE'),
            (' ' * 787000, 'local', False, 'QUERY_BATCH_INPUT_LIMIT'),
        ]:
            stdout, stderr = io.StringIO(), io.StringIO()
            calls = 0

            def execute(request, *, fail=fail, **kwargs):
                nonlocal calls
                calls += 1
                if fail and calls == 2:
                    raise RuntimeError('SYNTHETIC_FAILURE')
                return self.encode(request, **kwargs)

            with self.subTest(mode=mode, error=expected_error), mock.patch.dict(
                os.environ, {'SESSION_SEARCH_SEMANTIC_RECEIPT_DIR': str(self.receipts),
                             'SESSION_SEARCH_EMBEDDING_MODE': mode},
            ), mock.patch('session_search.semantic_operator._index_from_env', return_value=self.index), mock.patch(
                'session_search.semantic_operator._execute_from_env', return_value=execute
            ), mock.patch('sys.stdin', io.StringIO(raw)), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                rc = main(['--corpus', str(self.corpus), 'search-batch', '--limit', '1'])
            if expected_error is None:
                self.assertEqual(rc, 0)
                self.assertEqual([r['groups'][0]['text'] for r in json.loads(stdout.getvalue())['results']],
                                 ['alpha', 'beta'])
                self.assertEqual(stderr.getvalue(), '')
            else:
                self.assertEqual(rc, 1)
                self.assertEqual(stdout.getvalue(), '')
                self.assertEqual(stderr.getvalue(), 'SEMANTIC_OPERATOR_FAILED:' + expected_error + '\n')

    def test_batch_middle_failure_returns_no_evidence(self):
        from session_search.semantic_operator import operator_search_batch

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        original = self.index.search
        calls = 0

        def fail_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError('SYNTHETIC_FAILURE')
            return original(*args, **kwargs)

        with mock.patch.object(self.index, 'search', side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, 'SYNTHETIC_FAILURE'):
                operator_search_batch(self.corpus, self.receipts, self.index, self.encode,
                                      ['alpha', 'beta', 'alpha'])
        self.assertEqual(calls, 2)

    def test_batch_source_change_discards_all_results(self):
        from session_search.semantic_operator import operator_search_batch

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        original = self.index.search

        def changed(*args, **kwargs):
            result = original(*args, **kwargs)
            source = _write_capture(self.root / 'new.zip', 'session-new',
                                    [_message('n1', 'gamma', 4.0, role='user')], title='Synthetic new')
            if not getattr(changed, 'done', False):
                ingest_artifact(source, self.corpus)
                changed.done = True
            return result

        with mock.patch.object(self.index, 'search', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'SOURCE_CHANGED'):
                operator_search_batch(self.corpus, self.receipts, self.index, self.encode, ['alpha', 'beta'])

    def test_grouped_readback_uses_two_queries_and_preserves_ranked_groups(self):
        from session_search.local_semantic import readonly
        from session_search.semantic_operator import _bounded_source_groups

        plan = capture_generation(self.corpus)
        keys = dict(zip(plan.texts, plan.keys, strict=True))
        candidates = [{'text_sha': keys['beta'], 'score': 1.0},
                      {'text_sha': keys['alpha'], 'score': 0.5}]
        statements = []

        @contextlib.contextmanager
        def traced(path):
            with readonly(path) as db:
                db.set_trace_callback(statements.append)
                yield db

        with mock.patch('session_search.semantic_operator.readonly', traced):
            groups = _bounded_source_groups(self.corpus, plan, candidates, 3, 16384)
        self.assertEqual([g['text'] for g in groups], ['beta', 'alpha'])
        self.assertEqual([g['representative']['score'] for g in groups], [1.0, 0.5])
        self.assertEqual([[o['message_id'] for o in g['occurrences']] for g in groups],
                         [['m2'], ['m1', 'm3']])
        self.assertEqual(sum(stmt.lstrip().upper().startswith('SELECT') for stmt in statements), 2)

    def test_grouped_readback_does_not_fetch_over_budget_occurrences(self):
        from session_search.local_semantic import source_groups
        from session_search.semantic_operator import _bounded_source_groups

        plan = capture_generation(self.corpus)
        keys = dict(zip(plan.texts, plan.keys, strict=True))
        candidates = [{'text_sha': keys['beta'], 'score': 1.0},
                      {'text_sha': keys['alpha'], 'score': 0.5}]
        with mock.patch('session_search.semantic_operator.source_groups', wraps=source_groups) as fetch:
            groups = _bounded_source_groups(self.corpus, plan, candidates, 2, 16384)
        self.assertEqual([g['text'] for g in groups], ['beta'])
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(fetch.call_args.args[1], [('beta', 1.0)])

    def test_grouped_readback_rejects_missing_candidate_even_after_truncated_prefix(self):
        from dataclasses import replace
        from session_search.semantic_operator import _bounded_source_groups

        plan = capture_generation(self.corpus)
        keys = dict(zip(plan.texts, plan.keys, strict=True))
        invalid = replace(plan, texts=tuple('missing' if t == 'beta' else t for t in plan.texts))
        candidates = [{'text_sha': keys['alpha'], 'score': 1.0},
                      {'text_sha': keys['beta'], 'score': 0.5}]
        with self.assertRaisesRegex(ValueError, 'SOURCE_READBACK'):
            _bounded_source_groups(self.corpus, invalid, candidates, 1, 16384)

    def test_grouped_readback_matches_complete_prefix_under_unicode_and_count_budgets(self):
        from session_search.local_semantic import readonly, source_groups
        from session_search.semantic_operator import _bounded_source_groups

        text = 'Чай 🍵\n"чай"'
        source = _write_capture(self.root / 'unicode.zip', 'session-unicode',
                                [_message('u1', text, 4.0, role='user'),
                                 _message('u2', text, 5.0, role='assistant')], title='Unicode')
        ingest_artifact(source, self.corpus)
        plan = capture_generation(self.corpus)
        keys = dict(zip(plan.texts, plan.keys, strict=True))
        selected = [(text, 1.0), ('beta', 0.5), ('alpha', 0.0)]
        candidates = [{'text_sha': keys[t], 'score': score} for t, score in selected]
        with readonly(self.corpus / 'corpus.sqlite3') as db:
            full = source_groups(db, selected, None)
        def size(groups):
            return len(json.dumps(groups, sort_keys=True, separators=(',', ':')).encode('utf-8'))

        for count in (1, 2, 3, 5):
            for budget in (2, size(full[:1]) - 1, size(full[:1]), size(full[:2]), size(full)):
                with self.subTest(count=count, budget=budget):
                    expected = []
                    for group in full:
                        candidate = expected + [group]
                        if sum(g['occurrence_count'] for g in candidate) > count or size(candidate) > budget:
                            break
                        expected = candidate
                    self.assertEqual(_bounded_source_groups(self.corpus, plan, candidates, count, budget),
                                     expected)

    def test_grouped_readback_rejects_count_mismatch(self):
        from session_search.local_semantic import source_groups
        from session_search.semantic_operator import _bounded_source_groups

        plan = capture_generation(self.corpus)
        candidates = [{'text_sha': k, 'score': 0.5} for k in plan.keys]

        def incomplete(*args):
            groups = source_groups(*args)
            groups[-1]['occurrence_count'] = 0
            return groups

        with mock.patch('session_search.semantic_operator.source_groups', side_effect=incomplete):
            with self.assertRaisesRegex(ValueError, 'SOURCE_READBACK'):
                _bounded_source_groups(self.corpus, plan, candidates, 3, 16384)

    def test_search_reads_ranked_source_groups_and_duplicate_occurrences(self):
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        result = operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha', limit=2)
        self.assertEqual(result['status'], 'FOUND')
        self.assertEqual(result['coverage'], 'COMPLETE_PROJECTION')
        self.assertEqual(result['evidence_status'], 'UNADJUDICATED')
        self.assertEqual(result['currentness'], 'UNKNOWN_WITHOUT_SOURCE_WATERMARK')
        self.assertEqual([g['text'] for g in result['groups']], ['alpha', 'beta'])
        self.assertEqual([o['message_id'] for o in result['groups'][0]['occurrences']], ['m1', 'm3'])
        self.assertFalse(result['output_truncated'])
        self.assertEqual(self.calls[-1]['kind'], 'query')

    def test_search_rejects_missing_ready_before_inference(self):
        from session_search.semantic_operator import operator_search

        with self.assertRaisesRegex(ValueError, 'READY_RECEIPT_MISSING'):
            operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha')
        self.assertEqual(self.calls, [])

    def test_search_rejects_membership_mismatch_before_inference(self):
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        count = len(self.calls)
        self.transport.points.pop(next(iter(self.transport.points)))
        with self.assertRaisesRegex(ValueError, 'MEMBERSHIP_MISMATCH'):
            operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha')
        self.assertEqual(len(self.calls), count)

    def test_search_distinguishes_truncated_evidence_from_absence(self):
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        result = operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha', limit=2, max_occurrences=1)
        self.assertEqual(result['status'], 'TRUNCATED')
        self.assertEqual(result['candidate_count'], 2)
        self.assertEqual(result['groups'], [])
        self.assertTrue(result['output_truncated'])

    def test_search_fails_closed_if_source_changes_during_query(self):
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        original = self.index.search

        def changed(*args, **kwargs):
            result = original(*args, **kwargs)
            source = _write_capture(self.root / 'changed.zip', 'session-new',
                                    [_message('n1', 'gamma', 4.0, role='user')], title='Synthetic new')
            ingest_artifact(source, self.corpus)
            return result

        with mock.patch.object(self.index, 'search', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'SOURCE_CHANGED'):
                operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha')

    def test_search_rejects_foreign_or_short_candidate_roster(self):
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        generation = capture_generation(self.corpus).generation
        for candidates, error in [
            ([{"text_sha": "f" * 64, "score": 1.0}], "SOURCE_READBACK"),
            ([], "RESULT_ROSTER"),
        ]:
            with self.subTest(error=error), mock.patch.object(
                self.index, 'search', return_value={'generation': generation, 'candidates': candidates}
            ):
                with self.assertRaisesRegex(ValueError, error):
                    operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha', limit=1)

    def test_search_never_returns_partial_group_under_byte_budget(self):
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        full = operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha', limit=2)
        first_bytes = len(json.dumps(full['groups'][:1], sort_keys=True, separators=(',', ':')).encode())
        bounded = operator_search(self.corpus, self.receipts, self.index, self.encode,
                                  'alpha', limit=2, max_bytes=first_bytes)
        self.assertEqual(bounded['groups'], full['groups'][:1])
        self.assertTrue(bounded['output_truncated'])
        self.assertEqual(bounded['candidate_count'], 2)

    def test_search_rejects_current_source_without_matching_receipt(self):
        from session_search.semantic_operator import operator_search

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        source = _write_capture(self.root / 'new.zip', 'session-new',
                                [_message('n1', 'gamma', 4.0, role='user')], title='Synthetic new')
        ingest_artifact(source, self.corpus)
        with self.assertRaisesRegex(ValueError, 'READY_RECEIPT_MISSING'):
            operator_search(self.corpus, self.receipts, self.index, self.encode, 'alpha')

    def test_search_cli_reads_stdin_and_requires_local_encoder(self):
        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        for mode, expected_rc in [('local', 0), ('http', 1)]:
            stdout, stderr = io.StringIO(), io.StringIO()
            with self.subTest(mode=mode), mock.patch.dict(
                os.environ, {'SESSION_SEARCH_SEMANTIC_RECEIPT_DIR': str(self.receipts),
                             'SESSION_SEARCH_EMBEDDING_MODE': mode},
            ), mock.patch('session_search.semantic_operator._index_from_env', return_value=self.index), mock.patch(
                'session_search.semantic_operator._execute_from_env', return_value=self.encode
            ), mock.patch('sys.stdin', io.StringIO('alpha')), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                rc = main(['--corpus', str(self.corpus), 'search', '--limit', '1'])
            self.assertEqual(rc, expected_rc)
            if mode == 'local':
                self.assertEqual(json.loads(stdout.getvalue())['groups'][0]['text'], 'alpha')
                self.assertEqual(stderr.getvalue(), '')
            else:
                self.assertEqual(stdout.getvalue(), '')
                self.assertEqual(stderr.getvalue(), 'SEMANTIC_OPERATOR_FAILED:SEARCH_LOCAL_MODE_REQUIRED\n')

    def test_search_empty_verified_projection_is_not_evidence_of_absence(self):
        from session_search.semantic_operator import operator_search

        corpus = self.root / 'empty-corpus'
        source = _write_capture(self.root / 'blank.zip', 'empty-session',
                                [_message('blank', '   ', 1.0, role='user')], title='Synthetic empty')
        ingest_artifact(source, corpus)
        operator_refresh(corpus, self.receipts, self.index, self.encode)
        result = operator_search(corpus, self.receipts, self.index, self.encode, 'alpha')
        self.assertEqual(result['status'], 'NO_SIGNAL')
        self.assertEqual(result['evidence_status'], 'UNADJUDICATED')
        self.assertEqual(result['candidate_count'], 0)
        self.assertEqual(result['groups'], [])
        self.assertFalse(result['output_truncated'])
        self.assertEqual(self.calls, [])

    def test_capture_status_is_aggregate_only(self):
        result = capture_status(self.corpus)
        self.assertEqual(
            result,
            {
                'status': 'CAPTURED',
                'occurrences': 3,
                'distinct': 2,
                'verification_level': 'projection_consistency',
                'currentness': 'UNKNOWN_WITHOUT_SOURCE_WATERMARK',
            },
        )
        serialized = json.dumps(result, sort_keys=True)
        self.assertNotIn('alpha', serialized)
        self.assertNotIn('session-a', serialized)
        self.assertNotRegex(serialized, r'[0-9a-f]{64}')

    def test_refresh_publishes_private_immutable_ready_receipt_and_replay_is_idempotent(self):
        first = operator_refresh(
            self.corpus,
            self.receipts,
            self.index,
            self.encode,
            batch_size=1,
        )
        self.assertEqual(
            {key: first[key] for key in ('status', 'occurrences', 'distinct', 'encoded', 'reused')},
            {'status': 'READY', 'occurrences': 3, 'distinct': 2, 'encoded': 2, 'reused': 0},
        )
        self.assertTrue(first['receipt_created'])
        self.assertEqual(stat.S_IMODE(self.receipts.stat().st_mode), 0o700)
        files = list(self.receipts.glob('ready-*.json'))
        self.assertEqual(len(files), 1)
        self.assertEqual(stat.S_IMODE(files[0].stat().st_mode), 0o600)
        private = json.loads(files[0].read_text())
        self.assertEqual(private['status'], 'READY')
        self.assertRegex(private['generation'], r'^[0-9a-f]{64}$')
        self.assertNotIn('encoded', private)
        self.assertNotIn('batches', private)

        second = operator_refresh(
            self.corpus,
            self.receipts,
            self.index,
            self.encode,
            batch_size=2,
        )
        self.assertFalse(second['receipt_created'])
        self.assertEqual((second['encoded'], second['reused']), (0, 2))
        self.assertEqual(len(list(self.receipts.glob('ready-*.json'))), 1)

    def test_interrupted_refresh_publishes_no_ready_and_retry_reuses_verified_vectors(self):
        source = _write_capture(
            self.root / 'two.zip',
            'session-b',
            [
                _message('n1', 'gamma', 4.0, role='user'),
                _message('n2', 'delta', 5.0, role='assistant'),
            ],
            title='Synthetic B',
        )
        ingest_artifact(source, self.corpus)
        mapping = {
            'alpha': basis(0),
            'beta': basis(1),
            'gamma': basis(2),
            'delta': basis(3),
        }
        seen = []
        calls = 0

        def fail_second(request, *, traceparent=None):
            nonlocal calls
            calls += 1
            seen.extend(request['texts'])
            if calls == 2:
                raise RuntimeError('SYNTHETIC_INTERRUPTION')
            return {
                'recipe': request['recipe'],
                'vectors': [mapping[text] for text in request['texts']],
            }

        with self.assertRaisesRegex(RuntimeError, 'SYNTHETIC_INTERRUPTION'):
            operator_refresh(
                self.corpus,
                self.receipts,
                self.index,
                fail_second,
                batch_size=1,
            )
        self.assertEqual(list(self.receipts.glob('ready-*.json')), [])
        stored_after_failure = set(self.transport.points)
        self.assertEqual(len(stored_after_failure), 1)

        retry_seen = []

        def retry(request, *, traceparent=None):
            retry_seen.extend(request['texts'])
            return {
                'recipe': request['recipe'],
                'vectors': [mapping[text] for text in request['texts']],
            }

        result = operator_refresh(
            self.corpus,
            self.receipts,
            self.index,
            retry,
            batch_size=1,
        )
        self.assertEqual(result['status'], 'READY')
        self.assertEqual(result['encoded'], 3)
        self.assertEqual(result['reused'], 1)
        self.assertEqual(len(retry_seen), 3)
        self.assertNotIn(seen[0], retry_seen)
        self.assertEqual(len(list(self.receipts.glob('ready-*.json'))), 1)

    def test_broken_symlink_ready_receipt_fails_before_embedding_or_qdrant_mutation(self):
        plan = capture_generation(self.corpus)
        directory = _private_dir(self.receipts, self.corpus)
        path = ready_receipt_path(directory, plan.generation)
        path.symlink_to(directory / 'missing-target.json')

        with self.assertRaisesRegex(ValueError, 'SEMANTIC_RECEIPT_FILE'):
            operator_refresh(
                self.corpus,
                self.receipts,
                self.index,
                self.encode,
            )

        self.assertEqual(self.transport.points, {})
        self.assertEqual(self.calls, [])

    def test_source_change_after_receipt_preflight_fails_before_staging(self):
        from session_search import semantic_operator as module

        source = _write_capture(
            self.root / 'late.zip',
            'session-late',
            [_message('late-1', 'alpha', 9.0, role='user')],
            title='Late',
        )
        real_capture = module.capture_generation

        def capture_then_ingest(corpus):
            plan = real_capture(corpus)
            ingest_artifact(source, corpus)
            return plan

        with mock.patch.object(module, 'capture_generation', side_effect=capture_then_ingest):
            with self.assertRaisesRegex(ValueError, '^SOURCE_CHANGED$'):
                operator_refresh(
                    self.corpus, self.receipts, self.index, self.encode,
                )

        self.assertEqual(self.transport.points, {})
        self.assertEqual(self.calls, [])
        self.assertEqual(list(self.receipts.glob('ready-*.json')), [])

    def test_preflight_full_text_plan_is_released_before_qualification(self):
        from session_search import semantic_operator as module

        real_capture = module.capture_generation
        held = []

        def tracked_capture(corpus):
            plan = real_capture(corpus)
            held.append(weakref.ref(plan))
            return plan

        def qualified(*args, **kwargs):
            gc.collect()
            self.assertIsNone(held[0]())
            plan = real_capture(self.corpus)
            return {
                **plan.receipt(),
                'status': 'READY',
                'encoded': 0,
                'reused': len(plan.keys),
                'batches': 0,
                'evidence_status': 'UNADJUDICATED',
            }

        with mock.patch.object(module, 'capture_generation', side_effect=tracked_capture), mock.patch.object(
            module, 'qualify_generation', side_effect=qualified
        ):
            result = operator_refresh(
                self.corpus,
                self.receipts,
                self.index,
                self.encode,
            )
        self.assertEqual(result['status'], 'READY')

    def test_ready_publication_holds_corpus_mutation_lock(self):
        from session_search import semantic_operator as module

        source = _write_capture(
            self.root / 'late.zip',
            'session-late',
            [_message('late-1', 'late text', 9.0, role='user')],
            title='Late',
        )
        real_publish = module._publish_ready
        competing = []

        def publish_with_competing_ingest(*args, **kwargs):
            try:
                ingest_artifact(source, self.corpus)
            except RuntimeError as exc:
                competing.append(str(exc))
            else:
                competing.append('MUTATION_SUCCEEDED')
            return real_publish(*args, **kwargs)

        with mock.patch.object(module, '_publish_ready', side_effect=publish_with_competing_ingest):
            result = operator_refresh(
                self.corpus,
                self.receipts,
                self.index,
                self.encode,
            )
        self.assertEqual(result['status'], 'READY')
        self.assertEqual(competing, ['CORPUS_MUTATION_LOCKED'])

    def test_conflicting_existing_ready_receipt_is_never_overwritten(self):
        plan = capture_generation(self.corpus)
        directory = _private_dir(self.receipts, self.corpus)
        path = ready_receipt_path(directory, plan.generation)
        path.write_text(
            json.dumps({
                'schema': 'theseus.session-search-semantic-ready.v1',
                'status': 'READY',
                'generation': plan.generation,
                'sentinel': 'do-not-overwrite',
            }) + '\n'
        )
        path.chmod(0o600)
        before = path.read_bytes()

        with self.assertRaisesRegex(ValueError, 'SEMANTIC_RECEIPT_CONFLICT'):
            operator_refresh(
                self.corpus,
                self.receipts,
                self.index,
                self.encode,
            )

        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.transport.points, {})
        self.assertEqual(self.calls, [])

    def test_atomic_ready_conflict_preserves_existing_receipt(self):
        record = _ready_record(capture_generation(self.corpus).receipt())
        self.assertTrue(_publish_ready(self.receipts, self.corpus, record))
        path = ready_receipt_path(self.receipts, record["generation"])
        before = path.read_bytes()
        self.assertFalse(_publish_ready(self.receipts, self.corpus, record))
        conflict = {**record, "occurrences": record["occurrences"] + 1}
        with self.assertRaisesRegex(ValueError, "^SEMANTIC_RECEIPT_CONFLICT$") as caught:
            _publish_ready(self.receipts, self.corpus, conflict)
        diagnostic = "".join(traceback.format_exception(caught.exception))
        self.assertNotIn("FileExistsError:", diagnostic)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.receipts.iterdir()), [path])

    def test_status_requires_current_receipt_and_exact_qdrant_membership(self):
        missing = operator_status(self.corpus, self.receipts, self.index)
        self.assertEqual(missing['status'], 'UNREADY')
        self.assertEqual(missing['reason'], 'READY_RECEIPT_MISSING')
        self.assertFalse(self.receipts.exists())

        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        ready = operator_status(self.corpus, self.receipts, self.index)
        self.assertEqual(ready['status'], 'READY')
        self.assertEqual((ready['occurrences'], ready['distinct']), (3, 2))

        plan = capture_generation(self.corpus)
        stale = 'f' * 64
        self.index.store({stale: basis(2)})
        self.index.attach([stale], plan.generation)
        blocked = operator_status(self.corpus, self.receipts, self.index)
        self.assertEqual(blocked['status'], 'UNREADY')
        self.assertEqual(blocked['reason'], 'MEMBERSHIP_MISMATCH')

    def test_status_fails_closed_if_source_changes_during_membership_readback(self):
        operator_refresh(self.corpus, self.receipts, self.index, self.encode)

        class ChangingIndex:
            def __init__(inner_self, delegate, corpus):
                inner_self.delegate = delegate
                inner_self.corpus = corpus
                inner_self.changed = False

            def members(inner_self, generation):
                rows = inner_self.delegate.members(generation)
                if not inner_self.changed:
                    inner_self.changed = True
                    with sqlite3.connect(inner_self.corpus / 'corpus.sqlite3') as db:
                        db.execute(
                            'UPDATE sessions SET title=? WHERE session_id=?',
                            ('changed during status', 'session-a'),
                        )
                        db.commit()
                return rows

        result = operator_status(
            self.corpus,
            self.receipts,
            ChangingIndex(self.index, self.corpus),
        )
        self.assertEqual(result['status'], 'UNREADY')
        self.assertEqual(result['reason'], 'SOURCE_CHANGED')

    def test_source_remap_requires_new_receipt_but_reuses_vectors(self):
        first = operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        calls = len(self.calls)
        with sqlite3.connect(self.corpus / 'corpus.sqlite3') as db:
            db.execute(
                'UPDATE sessions SET title=?, coverage_state=?, coverage_reason=? WHERE session_id=?',
                ('remapped', 'PARTIAL', 'synthetic remap', 'session-a'),
            )
            db.commit()
        self.assertEqual(operator_status(self.corpus, self.receipts, self.index)['status'], 'UNREADY')
        second = operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        self.assertEqual((second['encoded'], second['reused']), (0, 2))
        self.assertEqual(len(self.calls), calls)
        self.assertEqual(len(list(self.receipts.glob('ready-*.json'))), 2)
        self.assertNotEqual(first['receipt_created'], False)

    def test_receipt_directory_must_be_private_and_outside_corpus(self):
        bad = self.corpus / 'receipts' / 'semantic'
        with self.assertRaisesRegex(ValueError, 'SEMANTIC_RECEIPT_LOCATION'):
            operator_refresh(self.corpus, bad, self.index, self.encode)
        self.assertEqual(self.transport.points, {})

        self.receipts.mkdir(mode=0o755)
        with self.assertRaisesRegex(ValueError, 'SEMANTIC_RECEIPT_NOT_PRIVATE'):
            operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        self.assertEqual(self.transport.points, {})

    def test_receipt_directory_requires_trusted_ancestor_ownership(self):
        from types import SimpleNamespace
        from session_search.semantic_operator import _safe_parent

        uid = os.getuid()
        other_uid = uid + 1 if uid != 0 else 1000
        for mode in (0o755, 0o1777):
            with self.subTest(mode=oct(mode)):
                self.assertFalse(_safe_parent(SimpleNamespace(
                    st_uid=other_uid, st_mode=stat.S_IFDIR | mode,
                )))
                self.assertTrue(_safe_parent(SimpleNamespace(
                    st_uid=0, st_mode=stat.S_IFDIR | mode,
                )))
        self.assertTrue(_safe_parent(SimpleNamespace(
            st_uid=uid, st_mode=stat.S_IFDIR | 0o700,
        )))
        self.assertFalse(_safe_parent(SimpleNamespace(
            st_uid=uid, st_mode=stat.S_IFDIR | 0o777,
        )))

    def test_receipt_directory_rejects_intermediate_symlink(self):
        attacker = self.root / 'attacker'
        attacker.mkdir(mode=0o700)
        parent = self.root / 'receipt-parent'
        parent.mkdir(mode=0o700)
        (parent / 'swapped').symlink_to(attacker, target_is_directory=True)
        requested = parent / 'swapped' / 'private-receipts'

        with self.assertRaisesRegex(ValueError, 'SEMANTIC_RECEIPT_SYMLINK'):
            _private_dir(requested, self.corpus)

        self.assertFalse((attacker / 'private-receipts').exists())

    def test_new_receipt_directory_fsyncs_each_created_parent_entry(self):
        nested = self.root / 'new-parent' / 'private-receipts'
        with mock.patch(
            'session_search.semantic_operator.os.fsync', wraps=os.fsync
        ) as fsync:
            directory = _private_dir(nested, self.corpus)

        self.assertEqual(directory, nested.resolve())
        self.assertGreaterEqual(fsync.call_count, 2)

    def test_refresh_lock_is_nonblocking_and_private(self):
        directory = _private_dir(self.receipts, self.corpus)
        with _refresh_lock(directory):
            with self.assertRaisesRegex(ValueError, 'SEMANTIC_REFRESH_LOCKED'):
                with _refresh_lock(directory):
                    pass
        lock = directory / '.refresh.lock'
        self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)

    def test_cli_capture_stdout_is_safe_aggregate(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = main(['--corpus', str(self.corpus), 'capture'])
        self.assertEqual(rc, 0)
        self.assertEqual(stderr.getvalue(), '')
        value = json.loads(stdout.getvalue())
        self.assertEqual(value['status'], 'CAPTURED')
        self.assertNotIn('alpha', stdout.getvalue())
        self.assertNotIn('session-a', stdout.getvalue())
        self.assertNotRegex(stdout.getvalue(), r'[0-9a-f]{64}')

    def test_local_embedding_mode_uses_trusted_model_env_without_cli_secret(self):
        model = self.root / 'model'
        model.mkdir()
        fake_encoder = mock.Mock()
        fake_encoder.encode.return_value = [basis(0)]
        with mock.patch.dict(
            os.environ,
            {
                'SESSION_SEARCH_EMBEDDING_MODE': 'local',
                'SESSION_SEARCH_LOCAL_MODEL': str(model),
            },
            clear=False,
        ), mock.patch(
            'session_search.local_user2.User2Encoder',
            return_value=fake_encoder,
        ) as constructor:
            execute = _execute_from_env()
            constructor.assert_not_called()
            result = execute({
                'recipe': capture_generation(self.corpus).receipt()['recipe'],
                'kind': 'query',
                'texts': ['synthetic query'],
            })
        constructor.assert_called_once_with(model.resolve())
        self.assertEqual(len(result['vectors']), 1)

    def test_http_embedding_mode_reads_token_only_from_environment(self):
        token = 's' * 40
        fake_execute = mock.Mock()
        fake_client = mock.Mock(execute=fake_execute)
        with mock.patch.dict(
            os.environ,
            {
                'SESSION_SEARCH_EMBEDDING_MODE': 'http',
                'SESSION_SEARCH_EMBEDDING_URL': 'https://embed.example/v1/embeddings',
                'SESSION_SEARCH_EMBEDDING_TOKEN': token,
            },
            clear=False,
        ), mock.patch(
            'session_search.semantic_operator.EmbeddingHTTPClient',
            return_value=fake_client,
        ) as constructor:
            execute = _execute_from_env()
        constructor.assert_called_once_with(
            'https://embed.example/v1/embeddings',
            token,
        )
        self.assertIs(execute, fake_execute)

    def test_cli_sanitizes_internal_exception_that_contains_secret_or_path(self):
        token = 'secret-token-that-must-never-be-printed-123456'
        self.receipts.mkdir(mode=0o700)
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.dict(
            os.environ,
            {'SESSION_SEARCH_SEMANTIC_RECEIPT_DIR': str(self.receipts)},
            clear=False,
        ), mock.patch(
            'session_search.semantic_operator._index_from_env',
            return_value=self.index,
        ), mock.patch(
            'session_search.semantic_operator._execute_from_env',
            return_value=self.encode,
        ), mock.patch(
            'session_search.semantic_operator.operator_refresh',
            side_effect=RuntimeError(token + ':' + str(self.root)),
        ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = main(['--corpus', str(self.corpus), 'refresh'])
        self.assertEqual(rc, 1)
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(stderr.getvalue(), 'SEMANTIC_OPERATOR_FAILED:RuntimeError\n')
        self.assertNotIn(token, stderr.getvalue())
        self.assertNotIn(str(self.root), stderr.getvalue())

    def test_ready_receipt_path_rejects_symlink_or_loose_file(self):
        operator_refresh(self.corpus, self.receipts, self.index, self.encode)
        plan = capture_generation(self.corpus)
        path = ready_receipt_path(self.receipts, plan.generation)
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'SEMANTIC_RECEIPT_FILE_NOT_PRIVATE'):
            operator_status(self.corpus, self.receipts, self.index)


if __name__ == '__main__':
    unittest.main()
