"""A provider export may observe a final answer before its generation ends."""
import hashlib
import json
import pathlib
import sqlite3
import tempfile
import unittest
import zipfile
from unittest import mock

import session_search.corpus_store as store

import test_chatgpt_export as fixtures
from session_search.chatgpt_export import materialize_export
from session_search.corpus_store import (
    CorpusPaths,
    ingest_artifact,
    ingest_many,
    ingest_reconciled_many,
    read_accepted_ledger,
    verify_corpus,
)


class ChatGPTCompletionTest(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = pathlib.Path(td.name)
        self.fixture = fixtures.ChatGPTExportAdapterTest()

    def export(self, label, text, *, complete, role="assistant", parent="u", merged=False, extend=False, foreign_turn=False, cid="streamed-answer"):
        root = self.root / label
        root.mkdir()
        f = self.fixture
        answer = f.message("m-a", role, "text", [text], 20.0)
        answer["channel"] = "final"
        answer["status"] = "finished_successfully" if complete else "in_progress"
        answer["end_turn"] = complete
        answer["metadata"] = (
            {"is_complete": True, "finish_details": {"type": "stop"}}
            if complete else {"disable_turn_actions": True}
        )
        if merged:
            answer["metadata"].update(
                is_merged_message=True, request_id="request", turn_id="turn",
                source_message_ids=["part-1", "part-2"] if extend else ["part-1"],
            )
        mapping = {
            "r": f.node("r", None, None),
            parent: f.node(parent, "r", f.message("m-u", "user", "text", ["question"], 10.0)),
        }
        if extend:
            trace = f.message("recap", "assistant", "reasoning_recap", ["recap"], 15.0)
            trace["metadata"].update(request_id="request", turn_id="foreign" if foreign_turn else "turn")
            mapping["extra"] = f.node("extra", parent, trace)
            parent = "extra"
        mapping["a"] = f.node("a", parent, answer)
        conv = f.conversation(cid=cid, current="a", mapping=mapping)
        source = f.write_export(root, [conv])
        return materialize_export(source, root / "children")[0]

    def legacy_child(self, proof, *, different_parent=False, unqualified=False, changed_source=False, malformed_request=False):
        manifest, payload = self.fixture.payload(proof)
        for msg in payload["messages"]:
            metadata = msg.get("metadata", {})
            if "chatgpt_source_lifecycle" in metadata:
                if unqualified:
                    metadata["chatgpt_source_lifecycle"]["status"] = "cancelled"
                else:
                    metadata.pop("chatgpt_source_lifecycle")
                if malformed_request:
                    metadata["chatgpt_source_metadata"]["request_id"] = []
                if changed_source:
                    metadata["chatgpt_source_metadata"]["unrelated_observation"] = True
        if different_parent:
            manifest["source_export_sha256"] = "f" * 64
        data = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        member = manifest["files"][0]["name"]
        manifest["files"][0].update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        target = self.root / "legacy.zip"
        with zipfile.ZipFile(target, "w") as z:
            z.writestr("manifest.json", json.dumps(manifest, sort_keys=True))
            z.writestr(member, data)
        return target

    def assert_completed_projection(self, corpus, expected_sources):
        paths = CorpusPaths.from_root(corpus)
        self.assertEqual(verify_corpus(corpus)["status"], "VERIFIED")
        with sqlite3.connect(paths.db) as db:
            rows = db.execute(
                "SELECT row_id,text FROM messages WHERE message_id=?", ("m-a",)
            ).fetchall()
            self.assertEqual(len(rows), 1)
            row_id, text = rows[0]
            self.assertEqual(text, "answer with uniquecontinuation")
            self.assertEqual(db.execute(
                "SELECT count(*) FROM message_sources WHERE message_row_id=?", (row_id,)
            ).fetchone()[0], expected_sources)
            self.assertEqual(db.execute(
                "SELECT count(*) FROM messages_fts WHERE messages_fts MATCH ? AND rowid=?",
                ("uniquecontinuation", row_id),
            ).fetchone()[0], 1)

    def test_adapter_preserves_observed_provider_lifecycle(self):
        partial = self.export("partial", "answer", complete=False)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        for source, status, end_turn in (
            (partial, "in_progress", False),
            (final, "finished_successfully", True),
        ):
            _, payload = self.fixture.payload(source)
            msg = next(m for m in payload["messages"] if m["id"] == "m-a")
            lifecycle = msg["metadata"]["chatgpt_source_lifecycle"]
            self.assertEqual(lifecycle["status"], status)
            self.assertIs(lifecycle["end_turn"], end_turn)
            self.assertEqual(lifecycle["channel"], "final")

    def test_legacy_observation_requires_same_snapshot_witness(self):
        proof = self.export("partial", "answer", complete=False)
        legacy = self.legacy_child(proof)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        corpus = self.root / "corpus"
        self.assertEqual(ingest_reconciled_many([legacy], corpus)["status"], "COMPLETE")
        prior = read_accepted_ledger(CorpusPaths.from_root(corpus))
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([final], corpus)
        self.assertEqual(read_accepted_ledger(CorpusPaths.from_root(corpus)), prior)
        self.assertEqual(ingest_reconciled_many([proof, final], corpus)["status"], "COMPLETE")
        self.assert_completed_projection(corpus, 3)
        ledger = read_accepted_ledger(CorpusPaths.from_root(corpus))
        self.assertEqual({sha: ledger[sha] for sha in prior}, prior)

    def test_completion_is_independent_of_ingest_order(self):
        partial = self.export("partial", "answer", complete=False)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        for i, sources in enumerate(((partial, final), (final, partial))):
            corpus = self.root / f"corpus-{i}"
            for source in sources:
                self.assertEqual(ingest_reconciled_many([source], corpus)["status"], "COMPLETE")
            self.assert_completed_projection(corpus, 2)

    def test_completed_prefix_is_not_a_completion_witness(self):
        first = self.export("first", "answer", complete=True)
        second = self.export("second", "answer with uniquecontinuation", complete=True)
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([first, second], self.root / "corpus")

    def test_nonprefix_partial_is_not_rewritten(self):
        first = self.export("first", "different", complete=False)
        second = self.export("second", "answer with uniquecontinuation", complete=True)
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([first, second], self.root / "corpus")

    def test_user_message_is_not_a_generation_transition(self):
        first = self.export("first", "answer", complete=False, role="user")
        second = self.export("second", "answer with uniquecontinuation", complete=True, role="user")
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([first, second], self.root / "corpus")

    def test_source_node_parent_change_is_not_a_generation_transition(self):
        first = self.export("first", "answer", complete=False)
        second = self.export("second", "answer with uniquecontinuation", complete=True, parent="v")
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([first, second], self.root / "corpus")

    def test_merged_answer_may_extend_ancestor_path_and_source_roster(self):
        partial = self.export("partial", "answer", complete=False, merged=True)
        final = self.export(
            "final", "answer with uniquecontinuation", complete=True, merged=True, extend=True,
        )
        corpus = self.root / "corpus"
        self.assertEqual(ingest_reconciled_many([partial, final], corpus)["status"], "COMPLETE")
        self.assert_completed_projection(corpus, 2)

    def test_parent_extension_without_merged_lineage_fails_closed(self):
        partial = self.export("partial", "answer", complete=False)
        final = self.export("final", "answer with uniquecontinuation", complete=True, extend=True)
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([partial, final], self.root / "corpus")

    def test_merged_parent_change_without_ancestor_prefix_fails_closed(self):
        partial = self.export("partial", "answer", complete=False, merged=True)
        final = self.export(
            "final", "answer with uniquecontinuation", complete=True, merged=True,
            extend=True, parent="v",
        )
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([partial, final], self.root / "corpus")

    def test_merged_path_extension_cannot_cross_turns(self):
        partial = self.export("partial", "answer", complete=False, merged=True)
        final = self.export(
            "final", "answer with uniquecontinuation", complete=True, merged=True,
            extend=True, foreign_turn=True,
        )
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([partial, final], self.root / "corpus")

    def test_single_artifact_path_also_reconciles_verified_completion(self):
        partial = self.export("partial", "answer", complete=False)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        for i, sources in enumerate(((partial, final), (final, partial))):
            corpus = self.root / f"direct-{i}"
            for source in sources:
                self.assertEqual(ingest_artifact(source, corpus)["status"], "INGESTED")
            self.assert_completed_projection(corpus, 2)

    def test_single_artifact_rejects_same_body_lifecycle_conflict_before_commit(self):
        partial = self.export("partial", "answer", complete=False)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        conflict = self.legacy_child(final, unqualified=True)
        corpus = self.root / "corpus"
        self.assertEqual(ingest_artifact(partial, corpus)["status"], "INGESTED")
        self.assertEqual(ingest_artifact(final, corpus)["status"], "INGESTED")
        self.assert_completed_projection(corpus, 2)
        paths = CorpusPaths.from_root(corpus)
        prior = read_accepted_ledger(paths)
        before = hashlib.sha256(paths.db.read_bytes()).hexdigest()
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_artifact(conflict, corpus)
        self.assertEqual(read_accepted_ledger(paths), prior)
        self.assertEqual(hashlib.sha256(paths.db.read_bytes()).hexdigest(), before)
        self.assert_completed_projection(corpus, 2)
        self.assertEqual(ingest_artifact(final, corpus)["status"], "ALREADY_INGESTED")

    def test_malformed_request_cannot_hide_same_snapshot_lifecycle_conflict(self):
        partial = self.export("partial", "answer", complete=False)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        conflict = self.legacy_child(final, unqualified=True, malformed_request=True)
        corpus = self.root / "corpus"
        ingest_reconciled_many([partial, final], corpus)
        paths = CorpusPaths.from_root(corpus)
        prior = read_accepted_ledger(paths)
        before = hashlib.sha256(paths.db.read_bytes()).hexdigest()
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_artifact(conflict, corpus)
        self.assertEqual(read_accepted_ledger(paths), prior)
        self.assertEqual(hashlib.sha256(paths.db.read_bytes()).hexdigest(), before)
        self.assert_completed_projection(corpus, 2)

    def test_unrelated_lifecycle_children_share_one_final_batch_verification(self):
        sources = [self.export(f"child-{i}", f"answer {i}", complete=True,
                               cid=f"independent-{i}") for i in range(8)]
        corpus = self.root / "batch"
        with mock.patch.object(store, "_populate_projection_from_entries",
                               wraps=store._populate_projection_from_entries) as replay:
            result = ingest_many(sources, corpus)
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual([r["status"] for r in result["results"]], ["INGESTED"] * len(sources))
        self.assertEqual(replay.call_count, 1)
        self.assertEqual(verify_corpus(corpus)["status"], "VERIFIED")

    def test_completion_preserves_exact_source_object_coordinates(self):
        proof = self.export("partial", "answer", complete=False)
        legacy = self.legacy_child(proof)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        sources = [legacy, proof, final]
        expected = set()
        for source in sources:
            manifest, payload = self.fixture.payload(source)
            sha = hashlib.sha256(source.read_bytes()).hexdigest()
            for position, message in enumerate(payload["messages"]):
                if message["id"] == "m-a":
                    digest = hashlib.sha256(json.dumps(message, ensure_ascii=False,
                        sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                    expected.add((sha, manifest["files"][0]["name"], position, digest))
        corpus = self.root / "corpus"
        ingest_reconciled_many(sources, corpus)
        self.assert_completed_projection(corpus, 3)
        with sqlite3.connect(CorpusPaths.from_root(corpus).db) as db:
            actual = set(db.execute(
                "SELECT a.sha256,p.member_name,ms.page_position,ms.source_object_sha256 "
                "FROM message_sources ms JOIN messages m ON m.row_id=ms.message_row_id "
                "JOIN payload_pages p ON p.page_id=ms.page_id "
                "JOIN artifacts a ON a.artifact_id=p.artifact_id WHERE m.message_id=?",
                ("m-a",)))
        self.assertEqual(actual, expected)

    def test_partial_witness_does_not_authorize_another_parent_snapshot(self):
        proof = self.export("partial", "answer", complete=False)
        unrelated = self.legacy_child(proof, different_parent=True)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([proof, unrelated, final], self.root / "corpus")

    def test_contradictory_lifecycle_in_same_snapshot_fails_closed(self):
        proof = self.export("partial", "answer", complete=False)
        conflicting = self.legacy_child(proof, unqualified=True)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([proof, conflicting, final], self.root / "corpus")

    def test_two_different_completed_versions_remain_conflicting(self):
        partial = self.export("partial", "answer", complete=False)
        first = self.export("first", "answer with uniquecontinuation", complete=True)
        second = self.export("second", "answer with other continuation", complete=True)
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([partial, first, second], self.root / "corpus")

    def test_same_parent_claim_cannot_replace_different_legacy_source_object(self):
        proof = self.export("partial", "answer", complete=False)
        changed = self.legacy_child(proof, changed_source=True)
        final = self.export("final", "answer with uniquecontinuation", complete=True)
        with self.assertRaisesRegex(RuntimeError, "FAILED_CONFLICTING_DUPLICATE"):
            ingest_reconciled_many([proof, changed, final], self.root / "corpus")
