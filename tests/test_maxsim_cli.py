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
