"""MaxSim adapter: synthetic collection only, no live transport."""

import copy
import unittest

from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.maxsim_matrix import DocumentSpec, build_point
from session_search.maxsim_index import MaxSimIndex
from session_search.user2_windows import WINDOW_RECIPE
from test_qdrant_index import FakeCollection, basis, key


class FakeMaxSim(FakeCollection):
    def __init__(self):
        super().__init__()
        self.params["vectors"]["multivector_config"] = {"comparator": "max_sim"}

    def __call__(self, method, path, body):
        if path != "/points/query?consistency=all":
            return super().__call__(method, path, body)
        self.calls.append((method, path, copy.deepcopy(body)))
        assert body["params"] == {"exact": True, "quantization": {"ignore": True}}
        assert body["with_vector"] is False
        (q,) = body["query"]
        g = body["filter"]["must"][0]["match"]["value"]
        rows = []
        for p in self.points.values():
            if g in p["payload"]["generations"]:
                score = max(
                    sum(a * b for a, b in zip(q, v, strict=True)) for v in p["vector"]
                )
                rows.append(
                    {
                        "id": p["id"],
                        "payload": copy.deepcopy(p["payload"]),
                        "score": score,
                    }
                )
        return {"points": sorted(rows, key=lambda r: -r["score"])[: body["limit"]]}


def point(name, n, generation, winner=0):
    spec = DocumentSpec(key(name), 505 + (n - 1) * 473)
    rows = (
        {"start": a, "end": b, "vector": basis(0 if i == winner else 1)}
        for i, (a, b) in enumerate(spec.intervals)
    )
    return build_point(spec, rows, generation, recipe=WINDOW_RECIPE)


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.transport = FakeMaxSim()
        self.index = MaxSimIndex(
            self.transport,
            NoOpTracerProvider().get_tracer("test"),
            NoOpMeterProvider().get_meter("test"),
        )

    def test_stage_reuse_and_generation_isolation(self):
        p, a = point("a", 2, "g1", 1)
        q, b = point("b", 1, "g1")
        self.assertEqual(self.index.stage(a, "g1", point=p), "INSERTED")
        self.assertEqual(self.index.stage(b, "g1", point=q), "INSERTED")
        self.assertEqual(self.index.stage(a, "g2"), "REUSED")
        before = copy.deepcopy(self.transport.points)
        self.assertEqual(self.index.stage(a, "g2"), "REUSED")
        self.assertEqual(self.transport.points, before)
        self.assertEqual(
            self.index.members({a.spec.text_sha: a, b.spec.text_sha: b}, "g1"), 2
        )
        self.assertEqual(self.index.members({a.spec.text_sha: a}, "g2"), 1)
        self.assertEqual(len([c for c in self.transport.calls if c[0] == "PUT"]), 2)
        result = self.index.search(basis(0), {a.spec.text_sha: a}, "g2")
        self.assertEqual(
            result["candidates"][0]["winning_window"], {"start": 473, "end": 978}
        )

    def test_missing_and_conflicting_matrix_never_written(self):
        p, a = point("a", 2, "g1", 1)
        with self.assertRaisesRegex(ValueError, "MISSING_MATRIX"):
            self.index.stage(a, "g1")
        self.index.stage(a, "g1", point=p)
        q, b = point("a", 2, "g2", 0)
        before = copy.deepcopy(self.transport.points)
        with self.assertRaisesRegex(ValueError, "MATRIX_DIGEST"):
            self.index.stage(b, "g2", point=q)
        self.assertEqual(self.transport.points, before)

    def test_reuse_detects_corrupt_existing_bytes(self):
        p, a = point("a", 2, "g1", 1)
        self.index.stage(a, "g1", point=p)
        self.transport.points[p["id"]]["vector"][0] = basis(0)
        with self.assertRaisesRegex(ValueError, "MATRIX_DIGEST"):
            self.index.stage(a, "g2")
        self.assertEqual(
            self.transport.points[p["id"]]["payload"]["generations"], ["g1"]
        )

    def test_exact_membership_and_empty(self):
        self.assertEqual(self.index.members({}, "g1"), 0)
        p, a = point("a", 1, "g1")
        q, b = point("b", 1, "g1")
        self.index.stage(a, "g1", point=p)
        self.index.stage(b, "g1", point=q)
        self.transport.scroll_cap = 1
        self.assertEqual(
            self.index.members({a.spec.text_sha: a, b.spec.text_sha: b}, "g1"), 2
        )
        with self.assertRaises(ValueError):
            self.index.members({a.spec.text_sha: a}, "g1")
        with self.assertRaises(ValueError):
            self.index.members({a.spec.text_sha: a}, "g2")

    def test_query_verifies_all_matrices_in_bounded_batches(self):
        expected = {}
        for name, n in (("a", 170), ("b", 170), ("c", 1)):
            p, identity = point(name, n, "g1", n - 1)
            self.index.stage(identity, "g1", point=p)
            expected[identity.spec.text_sha] = identity
        self.transport.calls.clear()
        result = self.index.search(basis(0), expected, "g1", limit=3)
        self.assertEqual(len(result["candidates"]), 3)
        reads = [
            c[2]["ids"]
            for c in self.transport.calls
            if c[1] == "/points?consistency=all"
        ]
        counts = {p["id"]: len(p["vector"]) for p in self.transport.points.values()}
        self.assertEqual(sum(sum(counts[i] for i in ids) for ids in reads), 341)
        self.assertTrue(all(sum(counts[i] for i in ids) <= 256 for ids in reads))
        self.assertTrue(all("vector" not in hit for hit in result["candidates"]))

    def test_wrong_collection_and_bad_query(self):
        self.transport.params["vectors"].pop("multivector_config")
        p, a = point("a", 1, "g1")
        with self.assertRaisesRegex(ValueError, "COLLECTION_CONFIG"):
            self.index.stage(a, "g1", point=p)
        self.assertEqual(self.transport.points, {})
        self.transport.params["vectors"]["multivector_config"] = {
            "comparator": "max_sim"
        }
        with self.assertRaises(ValueError):
            self.index.search(basis(0), {}, "g1", limit=51)

    def test_legacy_adapter_refuses_multivector_collection_before_write(self):
        from session_search.qdrant_index import QdrantIndex

        legacy = QdrantIndex(
            self.transport,
            NoOpTracerProvider().get_tracer("test"),
            NoOpMeterProvider().get_meter("test"),
        )
        with self.assertRaisesRegex(ValueError, "COLLECTION_CONFIG"):
            legacy.store({key("a"): basis(0)})
        self.assertFalse(self.transport.points)

    def test_successful_provider_write_without_readback_is_not_success(self):
        p, identity = point("a", 1, "g1")
        original = self.transport

        def ignore_write(method, path, body):
            if method == "PUT":
                return {"status": "completed"}
            return original(method, path, body)

        self.index.transport = ignore_write
        with self.assertRaisesRegex(ValueError, "MISSING_MATRIX"):
            self.index.stage(identity, "g1", point=p)
        self.assertFalse(self.transport.points)

    def test_query_rejects_wrong_score(self):
        p, identity = point("a", 1, "g1")
        self.index.stage(identity, "g1", point=p)
        original = self.transport

        def wrong_score(method, path, body):
            value = original(method, path, body)
            if path == "/points/query?consistency=all":
                value["points"][0]["score"] = 0.5
            return value

        self.index.transport = wrong_score
        with self.assertRaisesRegex(ValueError, "SCORE_MISMATCH"):
            self.index.search(basis(0), {identity.spec.text_sha: identity}, "g1")

    def test_query_rejects_incomplete_or_corrupt_result(self):
        p, a = point("a", 1, "g1")
        self.index.stage(a, "g1", point=p)
        expected = {a.spec.text_sha: a}
        original = self.transport

        def incomplete(method, path, body):
            if path == "/points/query?consistency=all":
                return {"points": []}
            return original(method, path, body)

        self.index.transport = incomplete
        with self.assertRaisesRegex(ValueError, "RESULT_ROSTER"):
            self.index.search(basis(0), expected, "g1")
        self.index.transport = original
        self.transport.points[p["id"]]["vector"][0] = basis(1)
        with self.assertRaisesRegex(ValueError, "MATRIX_DIGEST"):
            self.index.search(basis(0), expected, "g1")


if __name__ == "__main__":
    unittest.main()
