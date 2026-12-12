"""Source-bound MaxSim operator with a synthetic corpus and fake provider."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.corpus_store import ingest_artifact
from session_search.maxsim_index import MaxSimIndex
from session_search.maxsim_manifest import generation_id
from session_search.maxsim_operator import refresh, search
from session_search.semantic_generation import capture_generation
from session_search.user2_windows import WINDOW_RECIPE, plan_stream_document
from test_corpus_store import _message, _write_capture
from test_maxsim_index import FakeMaxSim
from test_qdrant_index import basis
from test_user2_windows import FakeTokenizer


class Encoder:
    tokenizer = FakeTokenizer()

    def __init__(self):
        self.encoded = []

    def encode_window_stream(self, text):
        self.encoded.append(text)
        rows = plan_stream_document(self.tokenizer, text)
        return WINDOW_RECIPE, (
            {"start": w.start, "end": w.end, "vector": basis(0 if text == "100" else 1)}
            for w in rows
        )

    def encode(self, texts, *, query):
        assert query and len(texts) == 1
        return [basis(0)]


class OperatorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.corpus = self.root / "corpus"
        self.receipts = self.root / "receipts"
        self.encoder = Encoder()
        self.transport = FakeMaxSim()
        self.index = MaxSimIndex(
            self.transport,
            NoOpTracerProvider().get_tracer("test"),
            NoOpMeterProvider().get_meter("test"),
        )
        self.ingest("one", ["100", "200", "100"])

    def ingest(self, name, texts):
        ingest_artifact(
            _write_capture(
                self.root / (name + ".zip"),
                name,
                [_message(str(i), t, float(i + 1)) for i, t in enumerate(texts)],
            ),
            self.corpus,
        )

    def refresh(self, **kwargs):
        return refresh(self.corpus, self.receipts, self.index, self.encoder, **kwargs)

    def search(self, **kwargs):
        return search(
            self.corpus, self.receipts, self.index, self.encoder, "question", **kwargs
        )

    def test_ready_search_replay_and_delta(self):
        plan = capture_generation(self.corpus)
        first = self.refresh()
        self.assertEqual(
            (first["status"], first["encoded"], first["reused"]), ("READY", 2, 0)
        )
        result = self.search(limit=2)
        self.assertEqual(result["status"], "FOUND")
        self.assertEqual([g["text"] for g in result["groups"]], ["100", "200"])
        self.assertEqual(result["groups"][0]["occurrence_count"], 2)
        self.assertEqual(result["groups"][0]["winning_window"], {"start": 0, "end": 1})
        self.assertEqual(len(result["request_ref"]), 32)
        again = self.refresh()
        self.assertEqual((again["encoded"], again["reused"]), (0, 2))
        self.assertFalse(again["receipt_created"])
        self.ingest("two", ["300"])
        with self.assertRaises(ValueError):
            self.search()
        second = self.refresh(previous_plan=plan)
        self.assertEqual((second["encoded"], second["reused"]), (1, 2))
        self.assertEqual(len(self.encoder.encoded), 3)
        self.assertEqual(len(self.search(limit=3)["groups"]), 3)
        self.assertEqual(
            sum(
                generation_id(plan) in p["payload"]["generations"]
                for p in self.transport.points.values()
            ),
            2,
        )

    def test_saved_generation_reuse_after_restart(self):
        previous = generation_id(capture_generation(self.corpus))
        self.refresh()
        self.ingest("two", ["300"])
        self.encoder = Encoder()
        result = self.refresh(previous_generation=previous)
        self.assertEqual((result["encoded"], result["reused"]), (1, 2))
        self.assertEqual(self.encoder.encoded, ["300"])

    def test_saved_generation_must_have_matching_ready(self):
        previous = generation_id(capture_generation(self.corpus))
        self.refresh()
        next(self.receipts.glob("maxsim-ready-*.json")).unlink()
        self.ingest("two", ["300"])
        before = len(self.transport.calls)
        with self.assertRaises(ValueError):
            self.refresh(previous_generation=previous)
        self.assertEqual(len(self.transport.calls), before)

    def test_invalid_prior_selector_refused(self):
        for selector in ("../other", "a" * 63, "A" * 64):
            with self.assertRaises(ValueError):
                self.refresh(previous_generation=selector)
        self.assertFalse(self.transport.points)

    def test_rebuild_lost_derived_collection_from_ready(self):
        self.refresh()
        original = self.search(limit=2)["groups"]
        self.transport.points.clear()
        self.encoder.encoded.clear()
        result = self.refresh()
        self.assertEqual(
            (result["status"], result["encoded"], result["reused"]), ("READY", 2, 0)
        )
        self.assertFalse(result["receipt_created"])
        self.assertEqual(self.search(limit=2)["groups"], original)

    def test_reconstruction_must_match_expected_identity(self):
        self.refresh()
        self.transport.points.clear()
        original = self.encoder.encode_window_stream

        def changed(text):
            recipe, rows = original(text)
            return recipe, ({**row, "vector": basis(3)} for row in rows)

        with patch.object(self.encoder, "encode_window_stream", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "MATRIX_DIGEST"):
                self.refresh()
        self.assertFalse(self.transport.points)

    def test_batched_operator_splits_long_documents_and_preserves_canonical_identity(self):
        import hashlib
        from session_search.maxsim_operator import _stage, _stage_batched
        from test_user2_windows import source

        texts = [source(80500), source(81000), "300"]
        pairs = [(hashlib.sha256(text.encode()).hexdigest(), text) for text in texts]
        previous, _, _ = _stage("old", pairs[:1], self.index, Encoder(), {})
        before = dict(self.transport.points)
        self.transport.calls.clear()
        encoded = Encoder()
        expected, new, reused = _stage_batched("new", pairs, self.index, encoded, previous)
        self.assertEqual((new, reused), (2, 1))
        self.assertEqual(encoded.encoded, texts[1:])
        self.assertEqual(list(expected), [key for key, _ in pairs])
        counts = {p["id"]: len(p["vector"]) for p in self.transport.points.values()}
        reads = [c[2]["ids"] for c in self.transport.calls
                 if c[1] == "/points?consistency=all"]
        self.assertEqual(len(reads), 4)
        self.assertTrue(all(sum(counts[i] for i in ids) <= 256 for ids in reads))
        for pid, row in before.items():
            self.assertEqual(self.transport.points[pid]["vector"], row["vector"])
        independent = FakeMaxSim()
        index = MaxSimIndex(independent, NoOpTracerProvider().get_tracer("test"),
                            NoOpMeterProvider().get_meter("test"))
        reference, _, _ = _stage("new", pairs, index, Encoder(), {})
        self.assertEqual(expected, reference)
        self.assertEqual(index.members(reference, "new"), 3)
        self.assertEqual(self.index.members(expected, "new"), 3)

    def test_operator_supports_index_candidate_ceiling(self):
        from session_search.qdrant_index import MAX_SEARCH_CANDIDATES

        self.refresh()
        self.assertEqual(self.search(limit=MAX_SEARCH_CANDIDATES)["candidate_count"], 2)
        with self.assertRaisesRegex(ValueError, "RESULT_LIMIT_INVALID"):
            self.search(limit=MAX_SEARCH_CANDIDATES + 1)

    def test_partial_stage_not_ready_and_replay(self):
        stage = self.index.stage
        calls = 0

        def fail_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("INTERRUPTED")
            return stage(*args, **kwargs)

        with patch.object(self.index, "stage", side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, "INTERRUPTED"):
                self.refresh()
        self.assertEqual(list(self.receipts.glob("maxsim-ready-*.json")), [])
        with self.assertRaises(ValueError):
            self.search()
        self.assertEqual(self.refresh()["status"], "READY")
        self.assertEqual(len(self.transport.points), 2)

    def test_bounded_refresh_resumes_without_reencoding_committed_batch(self):
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            first = self.refresh(max_batches=1)
            self.assertEqual(first["status"], "BUILDING")
            self.assertEqual(first["staged"], 1)
            self.assertEqual(len(self.encoder.encoded), 1)
            self.assertFalse(list(self.receipts.glob("maxsim-ready-*.json")))
            self.encoder = Encoder()
            second = self.refresh(max_batches=1)
        self.assertEqual(second["status"], "READY")
        self.assertEqual(len(self.encoder.encoded), 1)
        self.assertEqual(len(self.search(limit=2)["groups"]), 2)

    def test_resume_repairs_missing_checkpointed_matrix(self):
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            self.assertEqual(self.refresh(max_batches=1)["status"], "BUILDING")
            self.transport.points.clear()
            self.encoder = Encoder()
            result = self.refresh(max_batches=1)
        self.assertEqual(result["status"], "READY")
        self.assertEqual(len(self.encoder.encoded), 2)
        self.assertEqual(len(self.transport.points), 2)

    def test_interruption_after_committed_batch_reuses_it(self):
        stage = self.index.stage
        calls = 0

        def fail_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("INTERRUPTED")
            return stage(*args, **kwargs)

        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            with patch.object(self.index, "stage", side_effect=fail_second):
                with self.assertRaisesRegex(RuntimeError, "INTERRUPTED"):
                    self.refresh()
            self.assertFalse(list(self.receipts.glob("maxsim-ready-*.json")))
            self.assertEqual(len(list(self.receipts.glob("maxsim-stage-*.json"))), 1)
            self.encoder = Encoder()
            self.assertEqual(self.refresh()["status"], "READY")
        self.assertEqual(len(self.encoder.encoded), 1)

    def test_corrupt_checkpoint_fails_before_additional_writes(self):
        import json
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            self.refresh(max_batches=1)
            path = next(self.receipts.glob("maxsim-stage-*.json"))
            doc = json.loads(path.read_text())
            doc["rows"][0]["matrix_sha"] = "0" * 64
            path.write_text(json.dumps(doc))
            before = len(self.transport.calls)
            with self.assertRaisesRegex(ValueError, "CHECKPOINT_MISMATCH"):
                self.refresh(max_batches=1)
            self.assertEqual(len(self.transport.calls), before)
            self.assertFalse(list(self.receipts.glob("maxsim-ready-*.json")))

    def test_provider_refresh_excludes_other_provider(self):
        from session_search.deepseek_export import materialize_export
        from test_corpus_store import CorpusStatusTest
        source = CorpusStatusTest()._write_deepseek_source(self.root)
        ingest_artifact(materialize_export(source, self.root / "deep-out")[0], self.corpus)
        result = self.refresh(provider="chatgpt")
        self.assertEqual(result["distinct"], 2)
        self.assertEqual(set(self.encoder.encoded), {"100", "200"})
        self.assertEqual(result["provider"], "chatgpt")
        self.assertEqual(capture_generation(self.corpus).occurrences, 4)

    def test_source_change_during_stage_prevents_ready(self):
        stage = self.index.stage
        changed = False

        def mutate(*args, **kwargs):
            nonlocal changed
            result = stage(*args, **kwargs)
            if not changed:
                changed = True
                self.ingest("two", ["300"])
            return result

        with patch.object(self.index, "stage", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "SOURCE_CHANGED"):
                self.refresh()
        self.assertEqual(list(self.receipts.glob("maxsim-ready-*.json")), [])

    def test_selected_matrix_corruption_and_missing_membership(self):
        self.refresh()
        point = next(iter(self.transport.points.values()))
        original = point["vector"][0]
        point["vector"][0] = basis(2)
        with self.assertRaisesRegex(ValueError, "MATRIX_DIGEST"):
            self.search()
        point["vector"][0] = original
        point["payload"]["generations"] = []
        with self.assertRaisesRegex(ValueError, "GENERATION_ROSTER"):
            self.search()

    def test_manifest_without_ready_is_not_searchable(self):
        self.refresh()
        next(self.receipts.glob("maxsim-ready-*.json")).unlink()
        with self.assertRaises(ValueError):
            self.search()

    def test_output_budget_includes_winning_interval(self):
        self.refresh()
        result = self.search(max_bytes=2)
        self.assertEqual(result["status"], "TRUNCATED")
        self.assertEqual(result["groups"], [])
        self.assertTrue(result["output_truncated"])


if __name__ == "__main__":
    unittest.main()
