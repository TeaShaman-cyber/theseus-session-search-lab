"""Plan-local normalization reuse, with independent replay still mandatory."""
import collections
import unittest
from unittest.mock import patch

from session_search import corpus_store as c
from session_search.branch_routing import plan_projection_routes
import test_scoped_projection_reference as fixtures


class RoutePlanReuseTest(unittest.TestCase):
    def setUp(self):
        t=fixtures.ScopedReplayTest()
        t.setUp()
        self.addCleanup(t.doCleanups)
        self.t=t
        f=t.f
        official=t.export("a",[f.conversation(cid="one"),f.conversation(cid="two")])
        raw=f.write_raw_capture(t.root/"raw.zip","independent",[
            f.message("raw","user","text",["raw evidence"],10.0)])
        self.assertEqual(c.ingest_reconciled_many(official+[raw],t.corpus)["status"],"COMPLETE")
        self.entries=c.read_accepted_ledger(t.paths)

    def test_each_plan_entry_normalized_once_and_routes_equal(self):
        t=self.t
        expected=plan_projection_routes([c._normalize_accepted_entry(t.paths,sha,entry)
                                         for sha,entry in sorted(self.entries.items())])
        original=c._normalize_accepted_entry
        counts=collections.Counter()
        def observe(paths,sha,entry):
            counts[sha]+=1
            return original(paths,sha,entry)
        with patch.object(c,"_normalize_accepted_entry",side_effect=observe):
            actual=c._plan_projection_routes_for_entries(t.paths,self.entries)
        self.assertEqual(actual,expected)
        self.assertEqual(counts,{sha:1 for sha in self.entries})

    def test_full_audit_reads_every_entry_again_during_replay(self):
        t=self.t
        expected=c.verify_corpus(t.corpus)
        original=c._normalize_accepted_entry
        counts=collections.Counter()
        def observe(paths,sha,entry):
            counts[sha]+=1
            return original(paths,sha,entry)
        with patch.object(c,"_normalize_accepted_entry",side_effect=observe):
            self.assertEqual(c.verify_corpus(t.corpus),expected)
        self.assertEqual(counts,{sha:2 for sha in self.entries})

    def test_corruption_after_plan_is_detected_by_independent_replay(self):
        t=self.t
        original=c._plan_projection_routes_for_entries
        sha=next(sha for sha,entry in self.entries.items() if entry["source_adapter"]=="chatgpt-export")
        def corrupt(paths,entries):
            routes=original(paths,entries)
            c._artifact_blob_path(paths,sha).write_bytes(b"synthetic corruption")
            return routes
        with patch.object(c,"_plan_projection_routes_for_entries",side_effect=corrupt):
            with self.assertRaisesRegex(RuntimeError,"FAILED_INTEGRITY"):
                c.verify_corpus(t.corpus)

    def test_incomplete_official_family_still_rejected(self):
        entries=dict(self.entries)
        sha=next(sha for sha,e in entries.items() if e["source_adapter"]=="chatgpt-export")
        del entries[sha]
        with self.assertRaisesRegex(RuntimeError,"incomplete ChatGPT branch family"):
            c._plan_projection_routes_for_entries(self.t.paths,entries)
