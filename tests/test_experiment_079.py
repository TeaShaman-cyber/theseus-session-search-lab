import pathlib
import runpy
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROBE = ROOT / 'experiments/079-full-generation-generalization/probe.py'


class Experiment079Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probe = runpy.run_path(str(PROBE))

    def test_validate_panel_requires_unique_pair_and_session(self):
        row = {
            'pair_key': 'a' * 64,
            'query_text_sha': 'b' * 64,
            'target_text_sha': 'c' * 64,
            'session_id': 's1',
            'query_row_id': 1,
            'target_row_id': 2,
            'language': 'RU',
            'target_stratum': 'short',
        }
        panel = {
            'schema': 'theseus.session-search-experiment-079-panel.v1',
            'status': 'FROZEN_PRE_RANKING',
            'selection': {'score_calls_before_freeze': 0},
            'selected': [row],
        }
        self.probe['validate_panel'](panel)
        dup_pair = {**panel, 'selected': [row, {**row, 'session_id': 's2', 'query_row_id': 3, 'target_row_id': 4}]}
        with self.assertRaisesRegex(ValueError, 'PANEL_DUPLICATE_PAIR'):
            self.probe['validate_panel'](dup_pair)
        dup_session = {**panel, 'selected': [row, {**row, 'pair_key': 'd' * 64, 'query_text_sha': 'e' * 64, 'target_text_sha': 'f' * 64}]}
        with self.assertRaisesRegex(ValueError, 'PANEL_DUPLICATE_SESSION'):
            self.probe['validate_panel'](dup_session)

    def test_macro_mean_weights_strata_equally(self):
        self.assertAlmostEqual(self.probe['macro_mean']({'RU/short': 1.0, 'RU/long': 0.0, 'EN/short': 0.5, 'EN/long': 0.5}), 0.5)
        with self.assertRaisesRegex(ValueError, 'MACRO_STRATA'):
            self.probe['macro_mean']({'RU/short': 1.0})

    def test_exact_two_sided_binomial_and_holm_adjustment(self):
        self.assertAlmostEqual(self.probe["exact_two_sided_binomial"](7, 12), 0.7744140625)
        adjusted = self.probe["holm_adjust"]({"a": 0.01, "b": 0.04, "c": 0.8})
        self.assertEqual(adjusted, {"a": 0.03, "b": 0.08, "c": 0.8})

    def test_semantic_query_after_membership_does_not_rescan_membership(self):
        class FakeIndex:
            def __init__(self):
                self.calls = []
                self.members_called = False
            def members(self, *_args, **_kwargs):
                self.members_called = True
                raise AssertionError('members must not be called per query')
            def _call(self, method, path, body):
                self.calls.append((method, path, body))
                return {'points': [{'id': 'p1', 'payload': {'text_sha': 'a' * 64}, 'score': 1.0}]}
            def _selected(self, result, expected, limit):
                self.assert_result = (result, expected, limit)
                return {'a' * 64: result['points'][0]}
            def _verify_batch(self, keys, selected, expected, generation, query):
                self.verify_args = (keys, selected, expected, generation, query)
                return [{'text_sha': 'a' * 64, 'winning_window': {'start': 0, 'end': 2}, 'score': 1.0}]
        idx = FakeIndex()
        expected = {'a' * 64: object()}
        out = self.probe['semantic_query_after_membership'](idx, [1.0] + [0.0] * 383, expected, 'b' * 64, limit=1)
        self.assertFalse(idx.members_called)
        self.assertEqual(out['generation'], 'b' * 64)
        self.assertEqual(out['candidates'][0]['text_sha'], 'a' * 64)
        method, path, body = idx.calls[0]
        self.assertEqual((method, path), ('POST', '/points/query?consistency=all'))
        self.assertEqual(body['filter']['must'][0]['match']['value'], 'b' * 64)
        self.assertEqual(body['params'], {'exact': True, 'quantization': {'ignore': True}})


if __name__ == '__main__':
    unittest.main()
