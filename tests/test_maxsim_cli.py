"""MaxSim CLI uses explicit separate config and bounded stdin."""

import contextlib
import io
import json
import os
import unittest
from unittest.mock import patch

from session_search.maxsim_cli import main
import test_maxsim_operator as fixtures


class CLITest(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.OperatorTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.addCleanup(patch.stopall)
        patch.dict(
            os.environ,
            {
                "SESSION_SEARCH_CORPUS": str(fixture.corpus),
                "SESSION_SEARCH_MAXSIM_RECEIPT_DIR": str(fixture.receipts),
            },
            clear=True,
        ).start()
        self.index_patch = patch(
            "session_search.maxsim_cli._index_from_env", return_value=fixture.index
        )
        self.index_patch.start()
        self.model = patch(
            "session_search.maxsim_cli._encoder_from_env",
            side_effect=lambda: fixtures.Encoder(),
        ).start()

    def invoke(self, args, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with (
            patch("sys.stdin", io.StringIO(stdin)),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = main(args)
        return code, out.getvalue(), err.getvalue()

    def test_refresh_status_search(self):
        code, out, err = self.invoke(["refresh"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["encoded"], 2)
        self.assertNotIn("text_sha", out)
        self.model.reset_mock()
        code, out, err = self.invoke(["status"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["status"], "READY")
        self.assertEqual(json.loads(out)["verification_level"], "metadata_roster")
        self.model.assert_not_called()
        code, out, err = self.invoke(["search", "--limit", "2"], "question")
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        self.assertTrue(result["feedback_required"])
        self.assertEqual(len(result["groups"]), 2)

    def test_restart_uses_selected_saved_generation(self):
        from session_search.maxsim_manifest import generation_id
        from session_search.semantic_generation import capture_generation

        previous = generation_id(capture_generation(self.fixture.corpus))
        self.assertEqual(self.invoke(["refresh"])[0], 0)
        self.fixture.ingest("next", ["300"])
        os.environ["SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION"] = previous
        code, out, err = self.invoke(["refresh"])
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        self.assertEqual((result["encoded"], result["reused"]), (1, 2))

    def test_scoped_bounded_refresh_then_status(self):
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            code, out, err = self.invoke(["refresh", "--provider", "chatgpt", "--max-batches", "1"])
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out)["status"], "BUILDING")
            self.assertEqual(self.invoke(["status", "--provider", "chatgpt"])[0], 1)
            code, out, err = self.invoke(["refresh", "--provider", "chatgpt", "--max-batches", "1"])
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out)["status"], "READY")
        self.model.reset_mock()
        code, out, err = self.invoke(["status", "--provider", "chatgpt"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["provider"], "chatgpt")
        self.model.assert_not_called()

    def test_cloud_stage_uses_pinned_neon_without_corpus(self):
        from session_search.maxsim_cloud_refresh import prepare_plan
        from session_search.semantic_generation import capture_bound_generation
        from session_search.shard_bundle import build_bundle
        from test_maxsim_cloud_refresh import Reader
        import hashlib

        root = self.fixture.root
        inputs = root / "cloud-inputs"
        inputs.mkdir(mode=0o700)
        bundle = inputs / "source.zip"
        manifest = build_bundle(self.fixture.corpus, provider="chatgpt",
                                shard_id="chatgpt-0001", output_path=bundle)
        pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        plan, _ = capture_bound_generation(self.fixture.corpus, provider="chatgpt")
        doc = prepare_plan(plan, [pin], {"chatgpt-0001": bundle})
        path = inputs / "plan.json"
        path.write_text(json.dumps(doc))
        path.chmod(0o600)
        os.environ.pop("SESSION_SEARCH_CORPUS")
        os.environ["SESSION_SEARCH_NEON_SOURCE_CHATGPT_0001"] = "synthetic-connection"
        reader = Reader(pin, ["100", "200"])
        with patch("session_search.maxsim_cli.NeonTextSource", return_value=reader) as build_reader:
            code, out, err = self.invoke(["cloud-stage", "--source-plan", str(path),
                                          "--plan-sha256", doc["plan_sha256"]])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["status"], "STAGED_VERIFIED")
        self.assertEqual(set(reader.read_keys), {hashlib.sha256(t.encode()).hexdigest() for t in ("100", "200")})
        self.assertNotIn("synthetic-connection", out)
        build_reader.assert_called_once_with("synthetic-connection", shard_id=pin["shard_id"],
                                            generation=pin["generation_id"], provider=pin["provider"])
        self.assertFalse(list(self.fixture.receipts.glob("maxsim-ready-*.json")))

    def test_neon_job_cli_needs_no_local_receipt_directory(self):
        from unittest.mock import Mock
        os.environ.pop("SESSION_SEARCH_CORPUS")
        os.environ.pop("SESSION_SEARCH_MAXSIM_RECEIPT_DIR")
        os.environ["SESSION_SEARCH_MAXSIM_METADATA_URI"] = "synthetic-uri"
        os.environ["SESSION_SEARCH_MAXSIM_METADATA_DATABASE"] = "synthetic_db"
        os.environ["SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION"] = "c" * 64
        store = Mock()
        with (
            patch("session_search.maxsim_cli.NeonMetadata", return_value=store),
            patch("session_search.maxsim_cli.run_job", return_value={"status": "BUILDING"}) as job,
        ):
            code, out, err = self.invoke(["cloud-stage-neon", "--generation", "a" * 64,
                                          "--plan-sha256", "b" * 64, "--max-batches", "2"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {"status": "BUILDING"})
        self.assertEqual(job.call_args.args[:3], (store, "a" * 64, "b" * 64))
        self.assertEqual(job.call_args.kwargs, {"previous_generation": "c" * 64, "max_batches": 2})
        os.environ["SESSION_SEARCH_INDEX_SOURCE_URL"] = "https://router.example/index-source"
        os.environ["SESSION_SEARCH_INDEX_SOURCE_TOKEN"] = "synthetic-token"
        pins = {name: {"generation_id": "d" * 64, "provider": name.split("-")[0]}
                for name in ("future-0001", "gemini-0001")}
        readers = job.call_args.args[3](pins)
        self.assertEqual(set(readers), set(pins))
        self.assertTrue(all(reader.url == "https://router.example/index-source" for reader in readers.values()))
        self.assertTrue(all(reader.pin["generation_id"] == "d" * 64 for reader in readers.values()))


    def test_neon_job_cli_opt_in_ready_replay(self):
        from unittest.mock import Mock

        os.environ.pop("SESSION_SEARCH_CORPUS")
        os.environ["SESSION_SEARCH_MAXSIM_METADATA_URI"] = "synthetic-uri"
        os.environ["SESSION_SEARCH_MAXSIM_METADATA_DATABASE"] = "synthetic_db"
        with (
            patch("session_search.maxsim_cli.NeonMetadata", return_value=Mock()),
            patch("session_search.maxsim_cli.run_job", return_value={"status": "READY_RECEIPT_PRESENT"}) as job,
        ):
            code, out, err = self.invoke(["cloud-stage-neon", "--generation", "a" * 64,
                                          "--plan-sha256", "b" * 64, "--max-batches", "1",
                                          "--skip-ready"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["status"], "READY_RECEIPT_PRESENT")
        self.assertIs(job.call_args.kwargs["skip_ready"], True)

    def test_neon_job_local_source_uses_bound_corpus_without_router_config(self):
        from session_search.maxsim_cloud_refresh import prepare_plan_from_corpus
        from session_search.shard_bundle import build_bundle
        from test_maxsim_neon_job import MemoryLedger

        f = self.fixture
        bundle = f.root / "source.zip"
        manifest = build_bundle(f.corpus, provider="chatgpt",
                                shard_id="chatgpt-0001", output_path=bundle)
        pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        doc = prepare_plan_from_corpus(f.corpus, [pin], {"chatgpt-0001": bundle})
        gen = doc["generation"]
        store = MemoryLedger()
        store.records[f"maxsim-plan-{gen}.json"] = doc
        os.environ.pop("SESSION_SEARCH_CORPUS")
        os.environ.pop("SESSION_SEARCH_MAXSIM_RECEIPT_DIR")
        os.environ["SESSION_SEARCH_MAXSIM_METADATA_URI"] = "synthetic-uri"
        os.environ["SESSION_SEARCH_MAXSIM_METADATA_DATABASE"] = "synthetic_db"
        with (
            patch("session_search.maxsim_cli.NeonMetadata", return_value=store),
            patch("session_search.maxsim_cli.RouterTextSource") as router,
        ):
            code, out, err = self.invoke(["cloud-stage-neon", "--generation", gen,
                                          "--plan-sha256", doc["plan_sha256"],
                                          "--max-batches", "2",
                                          "--local-source-corpus", str(f.corpus)])
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        self.assertEqual((result["status"], result["encoded"]), ("STAGED_VERIFIED", 2))
        self.assertIsNone(store.writer)
        self.assertIn(f"maxsim-encoded-{gen}.json", store.records)
        self.assertNotIn(f"maxsim-ready-{gen}.json", store.records)
        router.assert_not_called()

    def test_bad_query_not_encoded(self):
        for query in ("", " " * 3, "x" * 8193):
            code, out, err = self.invoke(["search"], query)
            self.assertEqual(code, 1)
            self.assertEqual(out, "")
            self.assertIn("QUERY_INVALID", err)
        self.model.assert_not_called()

    def test_failure_does_not_echo_private_diagnostic(self):
        self.model.side_effect = RuntimeError("private query and path")
        code, out, err = self.invoke(["refresh"])
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "MAXSIM_OPERATOR_FAILED:RuntimeError\n")

    def test_legacy_collection_not_a_maxsim_default(self):
        self.index_patch.stop()
        os.environ["SESSION_SEARCH_QDRANT_COLLECTION_URL"] = (
            "https://legacy.invalid/collections/head"
        )
        code, out, err = self.invoke(["refresh"])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("CONFIG_MISSING_MAXSIM_COLLECTION_URL", err)
        self.model.assert_not_called()

    def test_legacy_config_not_a_maxsim_default(self):
        os.environ.pop("SESSION_SEARCH_MAXSIM_RECEIPT_DIR")
        os.environ["SESSION_SEARCH_SEMANTIC_RECEIPT_DIR"] = str(self.fixture.receipts)
        code, out, err = self.invoke(["refresh"])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("CONFIG_MISSING_MAXSIM_RECEIPT_DIR", err)


if __name__ == "__main__":
    unittest.main()
