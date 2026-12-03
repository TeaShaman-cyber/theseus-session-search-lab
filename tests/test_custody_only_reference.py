"""Synthetic research: preserve canonical rows while adding accepted evidence."""
from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch

from session_search import corpus_store as c
import test_scoped_projection_reference as fixture_module
from custody_only_reference import hybrid_replay, planned_hybrid_replay


class CustodyReferenceTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.ScopedReplayTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f = self.fixture.f

    def run_case(self, initial, later):
        t = self.fixture
        prepared = t.prepare(initial, later)
        target = t.root / "hybrid.sqlite3"
        receipt = hybrid_replay(t.paths, prepared[0], target, *prepared[1:])
        self.assertEqual(c._verify_projection(t.paths, target, ledger_override=prepared[2])["status"], "VERIFIED")
        self.assertEqual(c._semantic_projection_equal(target, t.paths.db), (True, None))
        planned_target = t.root / "planned-hybrid.sqlite3"
        planned_routes, planned_receipt = planned_hybrid_replay(
            t.paths, prepared[0], planned_target, *prepared[1:4])
        self.assertEqual(planned_routes, prepared[4])
        self.assertEqual(planned_receipt, receipt)
        self.assertEqual(c._semantic_projection_equal(planned_target, t.paths.db), (True, None))
        return prepared, target, receipt

    def rows(self, path, prefix=""):
        with closing(sqlite3.connect(path)) as db:
            return db.execute("SELECT * FROM messages WHERE session_id LIKE ? ORDER BY row_id",
                              (prefix+"%",)).fetchall()

    def fts_rows(self, path):
        with closing(sqlite3.connect(path)) as db:
            return {name: db.execute(f"SELECT * FROM {name} ORDER BY 1,2").fetchall()
                    for name in ("messages_fts_data", "messages_fts_idx",
                                 "messages_fts_docsize", "messages_fts_config")}

    def test_repeat_preserves_rows_and_adds_sources(self):
        t, f = self.fixture, self.f
        a = t.export("a", [f.conversation(cid="one"), f.conversation(cid="two")])
        b = t.export("b", [f.conversation(cid="one", current="a"), f.conversation(cid="two")])
        prepared, target, receipt = self.run_case(a, b)
        self.assertEqual(receipt["replayed"], 0)
        self.assertEqual(receipt["custody_only"], 4)
        self.assertEqual(self.rows(prepared[0]), self.rows(target))
        self.assertEqual(self.fts_rows(prepared[0]), self.fts_rows(target))
        self.assertGreater(len(c.semantic_snapshot(t.corpus, target)["sources"]),
                           len(c.semantic_snapshot(t.corpus, prepared[0])["sources"]))

    def test_mixed_new_branch_time_and_new_family_replay_only_affected(self):
        t, f = self.fixture, self.f
        single = f.conversation(cid="branch")
        del single["mapping"]["a"]
        corrected = f.conversation(cid="time")
        corrected["mapping"]["u"]["message"]["create_time"] = 5.0
        a = t.export("a", [single, f.conversation(cid="time"), f.conversation(cid="stable")])
        b = t.export("b", [f.conversation(cid="branch"), corrected,
                           f.conversation(cid="stable"), f.conversation(cid="new")])
        prepared, target, receipt = self.run_case(a, b)
        self.assertEqual(receipt["custody_only"], 2)
        self.assertEqual(receipt["replayed"], 9)
        self.assertEqual(self.rows(prepared[0], "stable"), self.rows(target, "stable"))

    def test_title_metadata_recomputed_without_message_changes(self):
        t, f = self.fixture, self.f
        a = t.export("a", [f.conversation(cid="one", title="Old")])
        b = t.export("b", [f.conversation(cid="one", title="New")])
        prepared, target, receipt = self.run_case(a, b)
        self.assertEqual(receipt["custody_only"], 2)
        self.assertEqual(receipt["replayed"], 0)
        self.assertEqual(self.rows(prepared[0]), self.rows(target))

    def test_raw_and_multimodal_are_not_eligible(self):
        t, f = self.fixture, self.f
        raw = f.write_raw_capture(t.root / "raw.zip", "raw", [
            f.message("m-b", "assistant", "text", ["answer B"], 30.0)])
        mm = f.conversation(cid="mm")
        mm["mapping"]["u"]["message"] = f.message("m-u", "user", "multimodal_text", ["question"], 10.0)
        a = t.export("a", [f.conversation(cid="raw"), mm]) + [raw]
        b = t.export("b", [f.conversation(cid="raw", current="a"), mm])
        prepared, _target, receipt = self.run_case(a, b)
        self.assertEqual(receipt["custody_only"], 0)
        self.assertEqual(receipt["replayed"], len(prepared[2]))

    def test_failed_custody_write_removes_candidate(self):
        t, f = self.fixture, self.f
        a = t.export("a", [f.conversation(cid="one")])
        b = t.export("b", [f.conversation(cid="one", current="a")])
        baseline, prior, current, old, new = t.prepare(a,b)
        before = baseline.read_bytes()
        target = t.root / "hybrid.sqlite3"
        with patch.object(c, "_insert_pages", side_effect=RuntimeError("synthetic failure")):
            with self.assertRaisesRegex(RuntimeError, "synthetic failure"):
                hybrid_replay(t.paths, baseline, target, prior, current, old, new)
        self.assertFalse(target.exists())
        self.assertEqual(before, baseline.read_bytes())

    def test_existing_destination_preserved(self):
        t, f = self.fixture, self.f
        a = t.export("a", [f.conversation(cid="one")])
        b = t.export("b", [f.conversation(cid="one", current="a")])
        baseline, prior, current, old, new = t.prepare(a,b)
        target = t.root / "hybrid.sqlite3"
        target.write_text("keep")
        with self.assertRaisesRegex(ValueError, "TARGET_EXISTS"):
            hybrid_replay(t.paths, baseline, target, prior, current, old, new)
        self.assertEqual(target.read_text(), "keep")

    def test_new_edited_branch_message_is_not_custody_only(self):
        t, f = self.fixture, self.f
        original = f.conversation(cid="one")
        edited = f.conversation(cid="one")
        edited["mapping"]["a"]["message"] = f.message("edited-a", "assistant", "text", ["edited answer"], 20.0)
        a = t.export("a", [original])
        b = t.export("b", [edited])
        prepared, target, receipt = self.run_case(a, b)
        self.assertEqual(receipt["custody_only"], 1)
        self.assertEqual(receipt["replayed"], 2)
        self.assertIn("edited answer", {row[11] for row in self.rows(target)})
        self.assertNotEqual(c._session_content_fingerprints(prepared[0]), c._session_content_fingerprints(target))

    def test_conflicting_same_id_is_not_silently_admitted(self):
        t, f = self.fixture, self.f
        # Single-branch official conversation avoids splitting the conflict
        # into different projected sessions.
        original = f.conversation(cid="one")
        del original["mapping"]["a"]
        edited = f.conversation(cid="one")
        del edited["mapping"]["a"]
        edited["mapping"]["b"]["message"]["content"]["parts"] = ["conflicting text"]
        a = t.export("a", [original])
        b = t.export("b", [edited])
        self.assertEqual(c.ingest_reconciled_many(a, t.corpus)["status"], "COMPLETE")
        prior = c.read_accepted_ledger(t.paths)
        old = c._plan_projection_routes_for_entries(t.paths, prior)
        current = dict(prior)
        for source in b:
            artifact = c.normalize_artifact(source)
            c._copy_artifact_blob(t.paths, artifact)
            current[artifact.artifact_sha256] = c._accepted_entry_for_artifact(artifact, c._utc_now())
        new = c._plan_projection_routes_for_entries(t.paths, current)
        target = t.root / "hybrid.sqlite3"
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            hybrid_replay(t.paths, t.paths.db, target, prior, current, old, new)
        self.assertFalse(target.exists())
        self.assertEqual(c.read_accepted_ledger(t.paths), prior)
        self.assertEqual(c.verify_corpus(t.corpus)["status"], "VERIFIED")

    def test_unaffected_unsupported_family_is_not_replayed(self):
        t, f = self.fixture, self.f
        raw = f.write_raw_capture(t.root / "raw.zip", "unrelated", [
            f.message("raw-id", "user", "text", ["old raw evidence"], 10.0)])
        a = t.export("a", [f.conversation(cid="one")]) + [raw]
        b = t.export("b", [f.conversation(cid="one", current="a")])
        prepared, target, receipt = self.run_case(a, b)
        self.assertEqual(receipt["custody_only"], 2)
        self.assertEqual(receipt["replayed"], 0)
        self.assertEqual(self.rows(prepared[0]), self.rows(target))

    def test_planned_failed_write_leaves_no_candidate(self):
        t, f = self.fixture, self.f
        a = t.export("a", [f.conversation(cid="one")])
        b = t.export("b", [f.conversation(cid="one", current="a")])
        baseline, prior, current, old, _ = t.prepare(a,b)
        target = t.root / "planned.sqlite3"
        before = baseline.read_bytes()
        with patch.object(c, "_insert_pages", side_effect=RuntimeError("synthetic failure")):
            with self.assertRaisesRegex(RuntimeError, "synthetic failure"):
                planned_hybrid_replay(t.paths, baseline, target, prior, current, old)
        self.assertFalse(target.exists())
        self.assertEqual(before, baseline.read_bytes())
