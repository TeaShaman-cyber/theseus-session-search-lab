"""Research-only component equivalence and the limit of local checks."""
from contextlib import closing
import sqlite3
import tempfile
from pathlib import Path
import unittest

from session_search import corpus_store as c
from session_search.branch_routing import ProjectionRoute
import test_scoped_projection_reference as fixtures
from partition_audit_reference import partition_routes, compare_parts


class PartitionTest(unittest.TestCase):
    def test_components_never_split_shared_stub_or_projected_identity(self):
        def r(a,b): return ProjectionRoute(a,b,"DIRECT","fixture")
        routes={"a":r("x","y"),"b":r("z","y"),"c":r("z","w"),
                "d":r("independent","independent"),"e":r("another","another")}
        parts=partition_routes(routes,max_artifacts=2)
        self.assertIn({"a","b","c"},parts)
        self.assertIn({"d","e"},parts)
        self.assertEqual(set.union(*parts),set(routes))
        self.assertEqual(sum(map(len,parts)),len(routes))

    def test_empty_initialized_projection_still_checks_config(self):
        with tempfile.TemporaryDirectory() as td:
            paths=c.CorpusPaths.from_root(Path(td))
            paths.ensure_layout()
            c._populate_projection_from_entries(paths,paths.db,{})
            self.assertEqual(compare_parts(paths,max_artifacts=2)["status"],
                             "LOCAL_STREAMS_EQUAL_GLOBAL_STATS_UNCHECKED")
            with closing(sqlite3.connect(paths.db)) as db:
                db.execute("INSERT INTO messages_fts(messages_fts,rank) VALUES('rank','bm25(0.0)')")
                db.commit()
            self.assertEqual(compare_parts(paths,max_artifacts=2),
                             {"status":"MISMATCH","component":"fts_config"})

    def test_empty_and_invalid_bound(self):
        self.assertEqual(partition_routes({},max_artifacts=2),[])
        with self.assertRaises(ValueError):
            partition_routes({},max_artifacts=0)


class PartitionAuditTest(unittest.TestCase):
    def setUp(self):
        t=fixtures.ScopedReplayTest();t.setUp()
        self.addCleanup(t.doCleanups)
        self.t=t
        f=t.f
        single=f.conversation(cid="changed")
        del single["mapping"]["a"]
        raw=f.write_raw_capture(t.root/"raw.zip","changed",[
            f.message("m-b","assistant","text",["answer B"],30.0),
            f.message("extra","assistant","text",["raw evidence"],35.0)])
        a=t.export("a",[single,f.conversation(cid="stable")])+[raw]
        b=t.export("b",[f.conversation(cid="changed"),f.conversation(cid="new")])
        t.prepare(a,b)

    def test_closed_partition_rows_match_full_oracle(self):
        t=self.t
        result=compare_parts(t.paths,max_artifacts=2)
        self.assertEqual(result["status"],"LOCAL_STREAMS_EQUAL_GLOBAL_STATS_UNCHECKED")
        self.assertGreater(result["parts"],1)
        self.assertEqual(result["artifacts"],len(c.read_accepted_ledger(t.paths)))
        self.assertEqual(c.verify_corpus(t.corpus)["status"],"VERIFIED")

    def test_projection_corruption_rejected(self):
        t=self.t
        with closing(sqlite3.connect(t.paths.db)) as db:
            db.execute("UPDATE messages SET text='wrong' WHERE role='assistant'")
            db.commit()
        result=compare_parts(t.paths,max_artifacts=2)
        self.assertEqual(result["status"],"MISMATCH")
        self.assertEqual(result["component"],"messages")

    def test_token_corruption_rejected_even_with_same_row_count(self):
        t=self.t
        with closing(sqlite3.connect(t.paths.db)) as db:
            rowid,text=db.execute("SELECT row_id,text FROM messages WHERE text<>'' LIMIT 1").fetchone()
            db.execute("INSERT INTO messages_fts(messages_fts,rowid,text) VALUES ('delete',?,?)",(rowid,text))
            db.execute("INSERT INTO messages_fts(rowid,text) VALUES (?,?)",(rowid,"changed tokens"))
            db.commit()
        result=compare_parts(t.paths,max_artifacts=2)
        self.assertEqual(result["status"],"MISMATCH")
        self.assertEqual(result["component"],"fts_vocab")

    def test_global_stats_are_not_proved_by_local_streams(self):
        t=self.t
        with closing(sqlite3.connect(t.paths.db)) as db:
            block=bytearray(db.execute("SELECT block FROM messages_fts_data WHERE id=1").fetchone()[0])
            block[-1]=(block[-1]+1)%128
            db.execute("UPDATE messages_fts_data SET block=? WHERE id=1",(bytes(block),))
            db.commit()
        result=compare_parts(t.paths,max_artifacts=2)
        self.assertEqual(result["status"],"LOCAL_STREAMS_EQUAL_GLOBAL_STATS_UNCHECKED")
        self.assertEqual(c.verify_corpus(t.corpus)["component"],"fts_global_stats")

    def test_corrupt_blob_outside_first_partition_not_ignored(self):
        t=self.t
        entries=c.read_accepted_ledger(t.paths)
        routes=c._plan_projection_routes_for_entries(t.paths,entries)
        parts=partition_routes(routes,max_artifacts=2)
        sha=next(iter(parts[-1]))
        c._artifact_blob_path(t.paths,sha).write_bytes(b"corrupt")
        result=compare_parts(t.paths,max_artifacts=2)
        self.assertEqual(result["status"],"FAILED_INTEGRITY")

    def test_source_object_corruption_rejected(self):
        t=self.t
        with closing(sqlite3.connect(t.paths.db)) as db:
            db.execute("UPDATE message_sources SET source_object_sha256='wrong'")
            db.commit()
        self.assertEqual(compare_parts(t.paths,max_artifacts=2),
                         {"status":"MISMATCH","component":"sources"})

    def test_corrupted_current_route_does_not_define_partition(self):
        t=self.t
        with closing(sqlite3.connect(t.paths.db)) as db:
            db.execute("UPDATE artifact_routes SET route_reason='wrong'")
            db.commit()
        self.assertEqual(compare_parts(t.paths,max_artifacts=2),
                         {"status":"MISMATCH","component":"routes"})
