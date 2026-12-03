"""Per-artifact lineage indexing preserves source validation and conflict checks."""
from contextlib import closing
import collections
import dataclasses
import sqlite3
import unittest
from unittest.mock import patch

from session_search import corpus_store as c
import test_scoped_projection_reference as fixtures


class LineageIndexTest(unittest.TestCase):
    def setUp(self):
        self.t = fixtures.ScopedReplayTest()
        self.t.setUp()
        self.addCleanup(self.t.doCleanups)

    def export(self, label, pointer="file-synthetic", count=5):
        f, t = self.t.f, self.t
        mapping = {"r": f.node("r", None, None)}
        parent = "r"
        for i in range(count):
            node = f"n{i}"
            raw = f.message(node, "user", "multimodal_text",
                            [f"caption {i}", {"content_type":"image_asset_pointer",
                                               "asset_pointer": pointer}], float(i+1))
            mapping[node] = f.node(node, parent, raw)
            parent = node
        return t.export(label, [f.conversation(cid="linked", current=parent,
                                              mapping=mapping, title=label)])[0]

    def prepare(self, sources):
        entries = {}
        for source in sources:
            artifact = c.normalize_artifact(source)
            c._copy_artifact_blob(self.t.paths, artifact)
            entries[artifact.artifact_sha256] = c._accepted_entry_for_artifact(
                artifact, "2026-01-01T00:00:00+00:00")
        return entries, c._plan_projection_routes_for_entries(self.t.paths, entries)

    def test_each_earlier_source_normalized_once_per_writer_call(self):
        entries, routes = self.prepare([self.export(f"snapshot-{i}") for i in range(3)])
        expected = {sha: 3-i for i, sha in enumerate(sorted(entries))}
        for label in ("one","two"):
            target = self.t.root / f"{label}.sqlite3"
            counts = collections.Counter()
            original = c.normalize_artifact
            def observe(path, *, original=original, counts=counts):
                artifact = original(path)
                counts[artifact.artifact_sha256] += 1
                return artifact
            with patch.object(c, "normalize_artifact", side_effect=observe):
                c._populate_projection_from_entries(self.t.paths, target, entries, routes)
            self.assertEqual(counts, expected)
            self.assertEqual(c._verify_projection(self.t.paths,target,ledger_override=entries)["status"],"VERIFIED")
        self.assertEqual(c._semantic_projection_equal(self.t.root/"one.sqlite3",self.t.root/"two.sqlite3"),(True,None))
        with closing(sqlite3.connect(self.t.root/"one.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM message_sources").fetchone()[0],30)

    def test_conflicting_linked_source_not_accepted(self):
        entries, routes = self.prepare([self.export("first"), self.export("second","file-other")])
        target = self.t.root / "conflict.sqlite3"
        with self.assertRaisesRegex(RuntimeError,"FAILED_CONFLICTING_DUPLICATE"):
            c._populate_projection_from_entries(self.t.paths,target,entries,routes)
        self.assertFalse(target.exists())

    def test_source_read_failure_aborts_reconstruction(self):
        entries,routes=self.prepare([self.export("first"),self.export("second")])
        original=c.normalize_artifact
        first=sorted(entries)[0]
        calls=collections.Counter()
        def observe(path):
            artifact=original(path)
            calls[artifact.artifact_sha256]+=1
            if artifact.artifact_sha256==first and calls[first]==2:
                raise ValueError("synthetic source read failure")
            return artifact
        target=self.t.root/"failed.sqlite3"
        with patch.object(c,"normalize_artifact",side_effect=observe):
            with self.assertRaisesRegex(ValueError,"synthetic source read failure"):
                c._populate_projection_from_entries(self.t.paths,target,entries,routes)
        self.assertFalse(target.exists())

    def test_wrong_linked_source_hash_rejected_on_first_index_read(self):
        entries,routes=self.prepare([self.export("first"),self.export("second")])
        original=c.normalize_artifact
        first=sorted(entries)[0]
        calls=collections.Counter()
        def observe(path):
            artifact=original(path)
            calls[artifact.artifact_sha256]+=1
            if artifact.artifact_sha256==first and calls[first]==2:
                return dataclasses.replace(artifact,artifact_sha256="0"*64)
            return artifact
        target=self.t.root/"wrong-hash.sqlite3"
        with patch.object(c,"normalize_artifact",side_effect=observe):
            with self.assertRaisesRegex(RuntimeError,"linked source artifact hash mismatch"):
                c._populate_projection_from_entries(self.t.paths,target,entries,routes)
        self.assertFalse(target.exists())

    def test_index_retains_distinct_lineages_for_same_projected_text(self):
        # Distinct message IDs can have identical projected canonical digests
        # while carrying different source digests.
        f,t=self.t.f,self.t
        def export(label):
            mapping={"r":f.node("r",None,None)}
            parent="r"
            for i in range(3):
                node=f"n{i}"
                raw=f.message(node,"user","multimodal_text",
                    ["same caption",{"content_type":"image_asset_pointer",
                                     "asset_pointer":f"file-{i}"}],float(i+1))
                mapping[node]=f.node(node,parent,raw)
                parent=node
            return t.export(label,[f.conversation(cid="linked",current=parent,
                                                  mapping=mapping,title=label)])[0]
        entries,routes=self.prepare([export("one"),export("two")])
        target=t.root/"distinct.sqlite3"
        c._populate_projection_from_entries(t.paths,target,entries,routes)
        self.assertEqual(c._verify_projection(t.paths,target,ledger_override=entries)["status"],"VERIFIED")
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM message_sources").fetchone()[0],12)
