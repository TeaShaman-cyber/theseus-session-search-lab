"""CLI dispatch and output contracts; no real corpus or remote services."""
import contextlib
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import sys
import unittest
import warnings
from unittest.mock import patch
import zipfile

from session_search import corpus, search, google_gemini_activity as gemini
from session_search import reconciliation, speed_booster_export as speed
import test_speed_booster_export as speed_fixture


def invoke(main, args):
    out, err = io.StringIO(), io.StringIO()
    with warnings.catch_warnings(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        # GC may finalize unrelated SQLite connections while stderr is redirected.
        warnings.simplefilter("ignore", ResourceWarning)
        try:
            code = main(args)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class InvokeIsolationTest(unittest.TestCase):
    def test_resource_warning_is_not_cli_stderr(self):
        def main(args):
            warnings.warn("synthetic unrelated finalizer", ResourceWarning)
            print("actual CLI error", file=sys.stderr)
            return 1

        with warnings.catch_warnings():
            warnings.simplefilter("always", ResourceWarning)
            self.assertEqual(invoke(main, []), (1, "", "actual CLI error\n"))


class IsolatedCliTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for module, names in [
            (corpus, ("ingest_many", "verify_corpus", "verify_projection_consistency", "rebuild_corpus", "corpus_status", "read_lock_status", "resolve_corpus_root")),
            (search, ("search", "search_corpus", "resolve_corpus_root")),
            (reconciliation, ("load_concept_registry", "reconcile_search")),
            (gemini, ("inspect_takeout", "reconcile_notebooklm_rescue", "ingest_takeout", "materialize_takeout")),
        ]:
            for name in names:
                stack.enter_context(patch.object(module, name, side_effect=AssertionError(f"unexpected CLI dispatch: {module.__name__}.{name}")))


class CorpusCliMatrix(IsolatedCliTest):
    def test_dispatch_exit_and_output(self):
        root = Path("synthetic")
        cases = [
            (["ingest", "a.zip"], "ingest_many", {"status": "COMPLETE", "results": [{"status": "ACCEPTED", "source": "a.zip"}]}, 0, "ACCEPTED a.zip"),
            (["ingest", "a.zip"], "ingest_many", {"status": "FAILED", "results": [{"status": "FAILED", "source": "a.zip"}]}, 1, "FAILED a.zip"),
            (["verify"], "verify_corpus", {"status": "VERIFIED"}, 0, "VERIFIED"),
            (["verify"], "verify_corpus", {"status": "FAILED"}, 1, "FAILED"),
            (["verify", "--mode", "projection"], "verify_projection_consistency", {"status": "PROJECTION_CONSISTENT"}, 0, "PROJECTION_CONSISTENT"),
            (["verify", "--mode", "projection"], "verify_projection_consistency", {"status": "FAILED"}, 1, "FAILED"),
            (["rebuild"], "rebuild_corpus", {"status": "REBUILT"}, 0, "REBUILT"),
            (["rebuild"], "rebuild_corpus", {"status": "FAILED"}, 1, "FAILED"),
            (["status"], "corpus_status", {"projection_status": "VERIFIED", "currentness": "UNKNOWN", "latest_accepted_at": 1, "latest_observed_message_time": 2}, 0, "CORPUS_STATUS projection=VERIFIED currentness=UNKNOWN latest_accepted_at=1 latest_observed_message_time=2"),
            (["lock-status"], "read_lock_status", {"locked": True}, 0, "LOCKED"),
            (["lock-status"], "read_lock_status", {"locked": False}, 0, "UNLOCKED"),
        ]
        for args, target, payload, expected, line in cases:
            for as_json in (False, True):
                with self.subTest(args=args, payload=payload, as_json=as_json):
                    with patch.object(corpus, "resolve_corpus_root", return_value=root) as resolve, patch.object(corpus, target, return_value=payload) as dispatch:
                        code, out, err = invoke(corpus.main, [*args, "--corpus", str(root), *(["--json"] if as_json else [])])
                        self.assertEqual((code, err), (expected, ""))
                        self.assertEqual(json.loads(out) if as_json else out.strip(), payload if as_json else line)
                        resolve.assert_called_once_with(str(root))
                        if target == "ingest_many":
                            dispatch.assert_called_once_with([Path("a.zip")], root)
                        elif target == "read_lock_status":
                            dispatch.assert_called_once_with(corpus.CorpusPaths.from_root(root))
                        else:
                            dispatch.assert_called_once_with(root)

    def test_exception_and_parser_failure(self):
        with patch.object(corpus, "resolve_corpus_root", side_effect=ValueError("synthetic root")):
            self.assertEqual(invoke(corpus.main, ["status"]), (1, "", "CORPUS FAILED: synthetic root\n"))
        code, out, err = invoke(corpus.main, ["verify", "--mode", "unknown"])
        self.assertEqual((code, out), (2, ""))
        self.assertIn("invalid choice", err)


class SearchCliMatrix(IsolatedCliTest):
    def test_db_rejects_corpus_only_options_before_search(self):
        for option, error in [
            (["--session", "s"], "--session requires corpus search"),
            (["--recall"], "--recall requires corpus search"),
            (["--reconcile-registry", "r.json"], "--reconcile-registry requires corpus search"),
        ]:
            with self.subTest(option=option), patch.object(search, "search") as dispatch:
                code, out, err = invoke(search.main, ["q", "--db", "local", *option])
                self.assertEqual((code, out), (2, ""))
                self.assertIn(error, err)
                dispatch.assert_not_called()

    def test_dispatch_modes_and_output(self):
        root = Path("synthetic")
        group = {"representative": {"session_id": "s", "session_coverage": "PARTIAL_SESSION_SLICE", "search_class": "dialogue", "ordinal": 0, "role": "user"}, "occurrence_count": 1, "text": "synthetic text"}
        row = {**group["representative"], "retrieval_basis": "CONTROLLED_ALIAS_EXPANSION", "promotion_eligibility": "CANDIDATE_ONLY", "text": "synthetic text"}
        receipt = {"state": "RECONCILED_CANDIDATE", "promotion_eligibility": "CANDIDATE_ONLY", "query_mode": "strict", "hits": [row]}
        for as_json in (False, True):
            with patch.object(search, "search", return_value=[group]) as dispatch:
                code, out, err = invoke(search.main, ["q", "--db", "local", *(["--json"] if as_json else [])])
                self.assertEqual((code, err), (0, ""))
                dispatch.assert_called_once_with("local", "q", ["dialogue", "evidence"], 8)
                self.assertEqual(json.loads(out) if as_json else out, [group] if as_json else "=== RESULT 1 occurrences=1 session=s coverage=PARTIAL_SESSION_SLICE scope=dialogue ordinal=0 role=user ===\nsynthetic text\n")
            with patch.object(search, "resolve_corpus_root", return_value=root), patch.object(search, "search_corpus", return_value=[group]) as dispatch:
                code, out, err = invoke(search.main, ["q", "--corpus", "synthetic", "--session", "s", "--scope", "trace", "--limit", "2", "--recall", *(["--json"] if as_json else [])])
                self.assertEqual((code, err), (0, ""))
                dispatch.assert_called_once_with(root, "q", ["trace"], 2, session_id="s", recall=True)
                self.assertEqual(json.loads(out) if as_json else out, [group] if as_json else "=== RESULT 1 occurrences=1 session=s coverage=PARTIAL_SESSION_SLICE scope=dialogue ordinal=0 role=user ===\nsynthetic text\n")
            with patch.object(search, "resolve_corpus_root", return_value=root), patch.object(reconciliation, "load_concept_registry", return_value={"concepts": []}) as load, patch.object(reconciliation, "reconcile_search", return_value=receipt) as dispatch:
                code, out, err = invoke(search.main, ["q", "--corpus", "synthetic", "--reconcile-registry", "r.json", *(["--json"] if as_json else [])])
                self.assertEqual((code, err), (0, ""))
                load.assert_called_once_with(Path("r.json"))
                dispatch.assert_called_once_with(root, "q", ["dialogue", "evidence"], 8, {"concepts": []}, session_id=None, recall=False)
                self.assertEqual(json.loads(out) if as_json else out, receipt if as_json else "=== RECONCILIATION state=RECONCILED_CANDIDATE promotion=CANDIDATE_ONLY mode=strict ===\n=== HIT 1 session=s coverage=PARTIAL_SESSION_SLICE scope=dialogue ordinal=0 role=user basis=CONTROLLED_ALIAS_EXPANSION promotion=CANDIDATE_ONLY ===\nsynthetic text\n")

    def test_invalid_root_and_registry(self):
        with patch.object(search, "resolve_corpus_root", side_effect=ValueError("bad root")):
            code, out, err = invoke(search.main, ["q"])
            self.assertEqual((code, out), (2, ""))
            self.assertIn("bad root", err)
        with patch.object(search, "resolve_corpus_root", return_value=Path("synthetic")), patch.object(reconciliation, "load_concept_registry", side_effect=ValueError("bad registry")):
            code, out, err = invoke(search.main, ["q", "--reconcile-registry", "r.json"])
            self.assertEqual((code, out), (2, ""))
            self.assertIn("bad registry", err)


class GeminiCliMatrix(IsolatedCliTest):
    def test_inspect_materialize_and_ingest(self):
        source = Path("source.tgz")
        with patch.object(gemini, "inspect_takeout", return_value={"status": "OBSERVED"}) as inspect, patch.object(gemini, "reconcile_notebooklm_rescue", return_value={"count": 1}) as reconcile:
            code, out, err = invoke(gemini.main, [str(source), "--inspect", "--existing-corpus", "root"])
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out), {"status": "OBSERVED", "notebooklm_reconciliation": {"count": 1}})
            inspect.assert_called_once_with(source)
            reconcile.assert_called_once_with(source, Path("root"))
        with patch.object(gemini, "inspect_takeout", return_value={"status": "OBSERVED"}), patch.object(gemini, "reconcile_notebooklm_rescue") as reconcile:
            code, out, err = invoke(gemini.main, [str(source), "--inspect"])
            self.assertEqual((code, json.loads(out), err), (0, {"status": "OBSERVED"}, ""))
            reconcile.assert_not_called()
        for status, expected in [("COMPLETE", 0), ("FAILED", 1)]:
            with patch.object(gemini, "ingest_takeout", return_value={"status": status}) as dispatch:
                code, out, err = invoke(gemini.main, [str(source), "--corpus", "root"])
                self.assertEqual((code, json.loads(out), err), (expected, {"status": status}, ""))
                dispatch.assert_called_once_with(source, Path("root"))
        with patch.object(gemini, "materialize_takeout", return_value=[Path("out/a.zip")]) as dispatch:
            code, out, err = invoke(gemini.main, [str(source), "--output-dir", "out"])
            self.assertEqual((code, json.loads(out), err), (0, {"artifacts": ["out/a.zip"], "count": 1}, ""))
            dispatch.assert_called_once_with(source, Path("out"))
        with patch.object(gemini, "materialize_takeout", side_effect=ValueError("synthetic failure")):
            self.assertEqual(invoke(gemini.main, [str(source), "--output-dir", "out"]), (1, "GOOGLE GEMINI MYACTIVITY IMPORT FAILED: synthetic failure\n", ""))


class OpeningEvidenceMatrix(unittest.TestCase):
    def test_opening_payload_boundaries(self):
        from session_search.artifact import normalize_artifact
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "source.json"
            source.write_text(json.dumps(speed_fixture.SpeedBoosterExportAdapterTest().export_object()))
            original = speed.materialize_export(source, root / "out")[0]
            normalized = normalize_artifact(original)
            opening = normalized.messages[0]
            self.assertEqual(speed._opening_evidence_from_artifact(original), ("user", opening.create_time, opening.text))
            for invalid in (replace(normalized, source_adapter="other"), replace(normalized, messages=())):
                with self.assertRaisesRegex(RuntimeError, "^RECONCILIATION_REQUIRED: accepted Speed Booster opening missing$"):
                    speed._opening_evidence_from_artifact(original, invalid)
            for files, payload, error in [
                ([], {}, "payload shape mismatch"),
                ([{"name": 1}], {}, "payload shape mismatch"),
                ([{"name": "a"}, {"name": "b"}], {}, "payload shape mismatch"),
                ([{"name": "a"}], [], "opening missing"),
                ([{"name": "a"}], {"messages": {}}, "opening missing"),
                ([{"name": "a"}], {"messages": []}, "opening missing"),
                ([{"name": "a"}], {"messages": [None]}, "opening missing"),
                ([{"name": "a"}], {"messages": [{"metadata": []}]}, "raw role missing"),
                ([{"name": "a"}], {"messages": [{"metadata": {}}]}, "raw role missing"),
            ]:
                with self.subTest(files=files, payload=payload):
                    blob = root / "malformed.zip"
                    with zipfile.ZipFile(blob, "w") as zf:
                        zf.writestr("manifest.json", json.dumps({"files": files}))
                        zf.writestr("a", json.dumps(payload))
                    with self.assertRaisesRegex(RuntimeError, "^RECONCILIATION_REQUIRED: accepted Speed Booster " + error + "$"):
                        speed._opening_evidence_from_artifact(blob, normalized)
