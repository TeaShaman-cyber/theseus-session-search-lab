"""Pure document-matrix contract, independent of the live Qdrant transport."""

import copy
import hashlib
import unittest

from session_search.local_semantic import RECIPE
from session_search.qdrant_index import point_id
from session_search.user2_windows import WINDOW_RECIPE
from session_search.maxsim_matrix import (
    DocumentSpec,
    build_point as _build_point,
    verify_matrix,
    matrix_point_id,
    verify_membership,
    verify_hit,
)

KEY = hashlib.sha256(b"synthetic document").hexdigest()
Q = [1.0] + [0.0] * 383
NEG = [-1.0] + [0.0] * 383
OTHER = [-0.8, 0.6] + [0.0] * 382


def windows(vectors):
    return [
        {"start": start, "end": end, "vector": vector}
        for (start, end), vector in zip(((0, 505), (473, 506)), vectors, strict=True)
    ]


def build_point(spec, rows, generation):
    return _build_point(spec, rows, generation, recipe=WINDOW_RECIPE)


class MatrixTest(unittest.TestCase):
    def setUp(self):
        self.spec = DocumentSpec(KEY, 506)
        self.point, self.identity = build_point(
            self.spec, iter(windows([NEG, OTHER])), "g1"
        )

    def test_encoder_recipe_must_match_before_consuming_stream(self):
        def unconsumable():
            raise AssertionError("encoder stream consumed")
            yield

        with self.assertRaisesRegex(ValueError, "RECIPE_MISMATCH"):
            _build_point(self.spec, unconsumable(), "g1", recipe=RECIPE)

    def test_full_matrix_readback_without_query(self):
        verify_matrix(self.point, self.identity, "g1")
        with self.assertRaisesRegex(ValueError, "MATRIX_DIGEST"):
            verify_matrix({**self.point, "vector": [NEG, NEG]}, self.identity, "g1")

    def test_isolated_recipe_and_negative_maximum(self):
        self.assertNotEqual(matrix_point_id(KEY), point_id(KEY))
        self.assertEqual(self.point["payload"]["recipe"], WINDOW_RECIPE)
        self.assertEqual(self.point["id"], matrix_point_id(KEY))
        hit = {**self.point, "score": -0.8}
        result = verify_hit(hit, self.identity, "g1", Q)
        self.assertAlmostEqual(result["score"], -0.8, places=6)
        self.assertEqual(result["winning_window"], {"start": 473, "end": 506})

    def test_tied_windows_choose_first(self):
        point, identity = build_point(self.spec, windows([NEG, NEG]), "g1")
        result = verify_hit({**point, "score": -1.0}, identity, "g1", Q)
        self.assertEqual(result["winning_window"], {"start": 0, "end": 505})

    def test_complete_ordered_stream_required(self):
        good = windows([NEG, OTHER])
        for bad in (
            good[:1],
            good[::-1],
            good + [good[-1]],
            [good[0], {**good[1], "end": 505}],
        ):
            with self.subTest(length=len(bad)):
                with self.assertRaisesRegex(ValueError, "WINDOW_ROSTER"):
                    build_point(self.spec, iter(bad), "g1")

    def test_late_encoder_failure_not_success(self):
        def broken():
            yield windows([NEG, OTHER])[0]
            raise RuntimeError("ENCODER_FAILED")

        with self.assertRaisesRegex(RuntimeError, "ENCODER_FAILED"):
            build_point(self.spec, broken(), "g1")

    def test_invalid_budget_and_vector(self):
        with self.assertRaises(ValueError):
            DocumentSpec(KEY, 505 + 256 * 473)
        for vector in ([0.0] * 384, [float("nan")] * 384, [True] + [0] * 383):
            with self.assertRaises(ValueError):
                build_point(self.spec, windows([NEG, vector]), "g1")

    def test_digest_and_score_cannot_be_substituted(self):
        for update in (
            {"vector": [OTHER, NEG], "score": -0.8},
            {"vector": [NEG, NEG], "score": -0.8},
            {"score": 0.0},
            {"score": float("nan")},
        ):
            with self.subTest(fields=list(update)):
                with self.assertRaises(ValueError):
                    verify_hit(
                        {**self.point, "score": -0.8, **update}, self.identity, "g1", Q
                    )

    def test_membership_exact_roster(self):
        row = {k: v for k, v in self.point.items() if k != "vector"}
        self.assertEqual(verify_membership(iter([row]), {KEY: self.identity}, "g1"), 1)
        self.assertEqual(verify_membership(iter([]), {}, "g1"), 0)
        for bad in ([], [row, row], [{**row, "id": point_id(KEY)}]):
            with self.assertRaises(ValueError):
                verify_membership(iter(bad), {KEY: self.identity}, "g1")
        for field, value in (
            ("recipe", RECIPE),
            ("matrix_sha", "0" * 64),
            ("token_count", 505),
            ("generations", ["g2"]),
            ("generations", ["g1", "g1"]),
            ("text_sha", "0" * 64),
        ):
            changed = copy.deepcopy(row)
            changed["payload"][field] = value
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    verify_membership(iter([changed]), {KEY: self.identity}, "g1")

    def test_membership_does_not_change_matrix_identity(self):
        changed = copy.deepcopy(self.point)
        changed["payload"]["generations"] = ["g1", "g2"]
        self.assertEqual(
            verify_membership(iter([changed]), {KEY: self.identity}, "g2"), 1
        )
        self.assertEqual(
            verify_hit({**changed, "score": -0.8}, self.identity, "g2", Q)[
                "winning_window"
            ],
            {"start": 473, "end": 506},
        )

    def test_generation_delta_matches_independent_fresh_roster(self):
        other = DocumentSpec("a" * 64, 506)
        fresh_spec = DocumentSpec("b" * 64, 506)
        reused, reused_identity = build_point(other, windows([OTHER, NEG]), "g1")
        prior = {KEY: self.identity, other.text_sha: reused_identity}
        self.assertEqual(verify_membership([self.point, reused], prior, "g1"), 2)
        updated = copy.deepcopy(reused)
        updated["payload"]["generations"].append("g2")
        added, added_identity = build_point(fresh_spec, windows([Q, NEG]), "g2")
        expected = {
            other.text_sha: reused_identity,
            fresh_spec.text_sha: added_identity,
        }
        rebuilt, rebuilt_identity = build_point(other, windows([OTHER, NEG]), "g2")
        self.assertEqual(rebuilt_identity, reused_identity)
        self.assertEqual(verify_membership([updated, added], expected, "g2"), 2)
        self.assertEqual(verify_membership([rebuilt, added], expected, "g2"), 2)
        for stale in ([updated], [updated, added, self.point]):
            with self.assertRaises(ValueError):
                verify_membership(stale, expected, "g2")
        self.assertEqual(verify_membership([self.point, updated], prior, "g1"), 2)
        self.assertEqual(
            verify_hit({**updated, "score": -0.8}, reused_identity, "g2", Q),
            verify_hit({**rebuilt, "score": -0.8}, rebuilt_identity, "g2", Q),
        )

    def test_long_document_final_window_and_independent_digest(self):
        import struct

        spec = DocumentSpec(KEY, 80057)
        roster = (
            {
                "start": i * 473,
                "end": min(i * 473 + 505, 80057),
                "vector": Q if i == 169 else NEG,
            }
            for i in range(170)
        )
        point, identity = build_point(spec, roster, "g1")
        expected = hashlib.sha256(
            struct.pack("<384f", *NEG) * 169 + struct.pack("<384f", *Q)
        ).hexdigest()
        self.assertEqual(identity.matrix_sha, expected)
        self.assertEqual(
            verify_hit({**point, "score": 1.0}, identity, "g1", Q)["winning_window"],
            {"start": 79937, "end": 80057},
        )

    def test_expected_source_spec_from_tokenizer(self):
        from tests.test_user2_windows import FakeTokenizer, source

        text = source(506)
        expected = DocumentSpec.from_text(FakeTokenizer(), text)
        self.assertEqual(expected.text_sha, hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(expected.token_count, 506)


if __name__ == "__main__":
    unittest.main()
