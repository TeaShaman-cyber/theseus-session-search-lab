"""Synthetic-only issue #59 pilot; full reconstruction is the oracle."""
from contextlib import closing
import itertools
import pathlib
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import test_chatgpt_export as fixtures
from session_search import corpus_store as c
from session_search.branch_routing import ProjectionRoute
from session_search.chatgpt_export import materialize_export
from scoped_projection_reference import affected_scope, replay_scope


def route(a, b):
    return ProjectionRoute(a, b, "DIRECT" if a == b else "BRANCH_MATCH", "fixture")


class ScopeGraphTest(unittest.TestCase):
    def test_union_closure_crosses_old_and_new_edges_and_stubs(self):
        old = {"a": route("base", "left"), "b": route("left", "other"),
               "c": route("right", "right"), "d": route("independent", "independent")}
        new = {**old, "a": route("base", "right"), "e": route("new", "other")}
        self.assertEqual(affected_scope(old, new),
                         ({"base", "left", "other", "right", "new"}, {"a", "b", "c", "e"}))

    def test_new_custody_is_work_even_when_route_identical(self):
        old = {"a": route("one", "one"), "b": route("two", "two")}
        self.assertEqual(affected_scope(old, {**old, "c": old["a"]}), ({"one"}, {"a", "c"}))
        self.assertEqual(affected_scope(old, old), (set(), set()))

    def test_exhaustive_small_graph_matches_fixed_point(self):
        routes = [route(a, b) for a in ("x", "y", "z") for b in ("x", "y", "z")]
        for a, b, a2, extra in itertools.product(routes, repeat=4):
            old = {"a": a, "b": b}
            new = {"a": a2, "b": b, "c": extra}
            touched = {"c"} | ({"a"} if a != a2 else set())
            vertices = set()
            edges = [(k, {r.accepted_session_id, r.projected_session_id})
                     for mapping in (old, new) for k, r in mapping.items()]
            while True:
                next_vertices = vertices | set().union(*(v for k, v in edges if k in touched))
                next_touched = touched | {k for k, v in edges if v & next_vertices}
                if (next_vertices, next_touched) == (vertices, touched):
                    break
                vertices, touched = next_vertices, next_touched
            self.assertEqual(affected_scope(old, new), (vertices, touched))

    def test_removed_artifact_rejected(self):
        with self.assertRaisesRegex(ValueError, "NON_APPEND_ONLY"):
            affected_scope({"a": route("x", "x")}, {})


class ScopedReplayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)
        self.corpus = self.root / "corpus"
        self.paths = c.CorpusPaths.from_root(self.corpus)
        self.f = fixtures.ChatGPTExportAdapterTest()

    def export(self, label, conversations):
        return materialize_export(self.f.write_export(self.root, conversations), self.root / label)

    def prepare(self, initial, later):
        self.assertEqual(c.ingest_reconciled_many(initial, self.corpus)["status"], "COMPLETE")
        self.assertEqual(c.verify_corpus(self.corpus)["status"], "VERIFIED")
        prior = c.read_accepted_ledger(self.paths)
        old = c._plan_projection_routes_for_entries(self.paths, prior)
        baseline = self.root / "baseline.sqlite3"
        with closing(sqlite3.connect(self.paths.db)) as src, closing(sqlite3.connect(baseline)) as dst:
            src.backup(dst)
        self.assertEqual(c.ingest_reconciled_many(later, self.corpus)["status"], "COMPLETE")
        current = c.read_accepted_ledger(self.paths)
        new = c._plan_projection_routes_for_entries(self.paths, current)
        return baseline, prior, current, old, new

    def compare(self, prepared):
        baseline, prior, current, old, new = prepared
        target = self.root / "candidate.sqlite3"
        actual = replay_scope(self.paths, baseline, target, prior, current, old, new)
        self.assertEqual(c._verify_projection(self.paths, target, ledger_override=current)["status"], "VERIFIED")
        self.assertEqual(c._semantic_projection_equal(target, self.paths.db), (True, None))
        self.assertEqual(c.semantic_snapshot(self.corpus, target), c.semantic_snapshot(self.corpus))
        return actual

    def test_rerouted_raw_and_new_family_keep_disjoint_rows(self):
        f = self.f
        single = f.conversation(cid="changed")
        del single["mapping"]["a"]
        raw = f.write_raw_capture(self.root / "raw.zip", "changed", [
            f.message("m-b", "assistant", "text", ["answer B"], 30.0),
            f.message("extra", "assistant", "text", ["raw-only"], 35.0)])
        a = self.export("a", [single, f.conversation(cid="stable")]) + [raw]
        b = self.export("b", [f.conversation(cid="changed"), f.conversation(cid="new")])
        prepared = self.prepare(a, b)
        baseline, _, current, old, new = prepared
        actual = self.compare(prepared)
        self.assertLess(len(actual["replayed"]), len(current))
        self.assertTrue(any(old[k] != new[k] for k in old))
        def stable_rows(db):
            with closing(sqlite3.connect(db)) as conn:
                return conn.execute("SELECT * FROM messages WHERE session_id LIKE 'stable%' ORDER BY row_id").fetchall()
        self.assertEqual(stable_rows(baseline), stable_rows(self.root / "candidate.sqlite3"))

    def test_repeated_export_needs_custody_even_if_content_same(self):
        a = self.export("a", [self.f.conversation(cid="one", current="b"), self.f.conversation(cid="two")])
        b = self.export("b", [self.f.conversation(cid="one", current="a"), self.f.conversation(cid="two")])
        prepared = self.prepare(a, b)
        baseline, _, current, _, _ = prepared
        actual = self.compare(prepared)
        self.assertEqual(len(actual["replayed"]), len(current))
        self.assertEqual(c._session_content_fingerprints(baseline), c._session_content_fingerprints(self.paths.db))

    def test_time_correction_and_missing_session(self):
        a = self.export("a", [self.f.conversation(cid="one"), self.f.conversation(cid="missing")])
        corrected = self.f.conversation(cid="one")
        corrected["mapping"]["u"]["message"]["create_time"] = 5.0
        b = self.export("b", [corrected])
        prepared = self.prepare(a, b)
        actual = self.compare(prepared)
        self.assertTrue(all(s.startswith("one") for s in actual["sessions"]))
        self.assertNotEqual(c._session_content_fingerprints(prepared[0]), c._session_content_fingerprints(self.paths.db))

    def test_failure_leaves_original_and_no_partial_candidate(self):
        a = self.export("a", [self.f.conversation(cid="one")])
        b = self.export("b", [self.f.conversation(cid="two")])
        baseline, prior, current, old, new = self.prepare(a,b)
        original = baseline.read_bytes()
        target = self.root / "candidate.sqlite3"
        with patch.object(c, "apply_normalized_artifact_to_projection", side_effect=RuntimeError("synthetic failure")):
            with self.assertRaisesRegex(RuntimeError, "synthetic failure"):
                replay_scope(self.paths, baseline, target, prior, current, old, new)
        self.assertFalse(target.exists())
        self.assertEqual(baseline.read_bytes(), original)
