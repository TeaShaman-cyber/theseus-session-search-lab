import os
import pathlib
import runpy
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROBE = ROOT / 'experiments/079-full-generation-generalization/probe.py'


class Experiment079Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probe = runpy.run_path(str(PROBE))
        cls.common = runpy.run_path(str(ROOT / "experiments/retrieval_benchmark_common.py"))

    @staticmethod
    def panel_rows():
        rows = []
        for index, (language, target_stratum) in enumerate(
            (("RU", "short"), ("RU", "long"), ("EN", "short"), ("EN", "long")), start=1
        ):
            rows.append(
                {
                    "pair_key": f"{index:064x}",
                    "query_text_sha": f"{index + 10:064x}",
                    "target_text_sha": f"{index + 20:064x}",
                    "session_id": f"s{index}",
                    "query_row_id": index * 2 - 1,
                    "target_row_id": index * 2,
                    "language": language,
                    "target_stratum": target_stratum,
                }
            )
        return rows

    def test_validate_panel_requires_unique_pair_session_and_all_strata(self):
        rows = self.panel_rows()
        panel = {
            "schema": "theseus.session-search-experiment-079-panel.v1",
            "status": "FROZEN_PRE_RANKING",
            "selection": {"score_calls_before_freeze": 0},
            "selected": rows,
        }
        self.probe["validate_panel"](panel)

        dup_pair = {
            **panel,
            "selected": [*rows, {**rows[0], "session_id": "s5", "query_row_id": 9, "target_row_id": 10}],
        }
        with self.assertRaisesRegex(ValueError, "PANEL_DUPLICATE_PAIR"):
            self.probe["validate_panel"](dup_pair)

        dup_session_row = {
            **rows[0],
            "pair_key": "f" * 64,
            "query_text_sha": "e" * 64,
            "target_text_sha": "d" * 64,
        }
        dup_session = {**panel, "selected": [*rows, dup_session_row]}
        with self.assertRaisesRegex(ValueError, "PANEL_DUPLICATE_SESSION"):
            self.probe["validate_panel"](dup_session)

        missing = {**panel, "selected": rows[:-1]}
        with self.assertRaisesRegex(ValueError, "PANEL_MISSING_STRATA"):
            self.probe["validate_panel"](missing)

    def test_macro_mean_weights_strata_equally(self):
        self.assertAlmostEqual(self.probe['macro_mean']({'RU/short': 1.0, 'RU/long': 0.0, 'EN/short': 0.5, 'EN/long': 0.5}), 0.5)
        with self.assertRaisesRegex(ValueError, 'MACRO_STRATA'):
            self.probe['macro_mean']({'RU/short': 1.0})

    def test_exact_two_sided_binomial_and_holm_adjustment(self):
        self.assertEqual(self.probe["exact_two_sided_binomial"](0, 69), 2 / (2**69))
        self.assertAlmostEqual(self.probe["exact_two_sided_binomial"](7, 12), 0.7744140625)
        adjusted = self.probe["holm_adjust"]({"a": 0.01, "b": 0.04, "c": 0.8})
        self.assertEqual(adjusted, {"a": 0.03, "b": 0.08, "c": 0.8})

    def test_private_result_parent_is_never_chmodded_and_exact_replay_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            parent = pathlib.Path(td)
            os.chmod(parent, 0o755)
            before = parent.stat().st_mode & 0o777
            with self.assertRaisesRegex(ValueError, "PRIVATE_PARENT_MODE"):
                self.common["_atomic_private_json"](parent / "result.json", {"value": 1})
            self.assertEqual(parent.stat().st_mode & 0o777, before)
            self.assertFalse((parent / "result.json").exists())

        with tempfile.TemporaryDirectory() as td:
            parent = pathlib.Path(td)
            path = parent / "result.json"
            self.assertTrue(self.common["_atomic_private_json"](path, {"value": 1}))
            self.assertFalse(self.common["_atomic_private_json"](path, {"value": 1}))
            with self.assertRaisesRegex(ValueError, "PRIVATE_RESULT_EXISTS"):
                self.common["_atomic_private_json"](path, {"value": 2})

    def test_embedding_endpoint_is_bound_to_accepted_origin(self):
        accepted = self.probe["ACCEPTED_EMBEDDING_ENDPOINT"]
        self.assertEqual(self.probe["_checked_embedding_endpoint"](accepted), accepted)
        with self.assertRaisesRegex(ValueError, "EMBEDDING_ENDPOINT_MISMATCH"):
            self.probe["_checked_embedding_endpoint"](
                "https://example.invalid/v1/embeddings"
            )

    def test_semantic_query_preserves_selected_readback_batches(self):
        keys = ["a" * 64, "b" * 64]
        class FakeIndex:
            def __init__(self):
                self.verify_calls = []
            def _call(self, _method, _path, _body):
                return {"points": [
                    {"id": "p1", "payload": {"text_sha": keys[0]}, "score": 2.0},
                    {"id": "p2", "payload": {"text_sha": keys[1]}, "score": 1.0},
                ]}
            def _selected(self, result, _expected, _limit):
                return {keys[0]: result["points"][0], keys[1]: result["points"][1]}
            def _verify_batch(self, batch, _selected, _expected, _generation, _query):
                self.verify_calls.append(list(batch))
                return [{"text_sha": key, "winning_window": {"start": 0, "end": 1}, "score": 1.0} for key in batch]
        idx = FakeIndex()
        def batcher(_selected, _expected):
            return [[keys[0]], [keys[1]]]
        out = self.probe["semantic_query_after_membership"](
            idx, [1.0] + [0.0] * 383, {key: object() for key in keys}, "c" * 64, limit=2, batcher=batcher
        )
        self.assertEqual(idx.verify_calls, [[keys[0]], [keys[1]]])
        self.assertEqual([row["text_sha"] for row in out["candidates"]], keys)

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
        batches = []
        def batcher(selected, _expected):
            keys = list(selected)
            batches.append(keys)
            return [keys]
        out = self.probe['semantic_query_after_membership'](idx, [1.0] + [0.0] * 383, expected, 'b' * 64, limit=1, batcher=batcher)
        self.assertFalse(idx.members_called)
        self.assertEqual(batches, [['a' * 64]])
        self.assertEqual(out['generation'], 'b' * 64)
        self.assertEqual(out['candidates'][0]['text_sha'], 'a' * 64)
        method, path, body = idx.calls[0]
        self.assertEqual((method, path), ('POST', '/points/query?consistency=all'))
        self.assertEqual(body['filter']['must'][0]['match']['value'], 'b' * 64)
        self.assertEqual(body['params'], {'exact': True, 'quantization': {'ignore': True}})


if __name__ == '__main__':
    unittest.main()
