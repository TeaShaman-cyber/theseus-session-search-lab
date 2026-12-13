"""Owner evidence is an input, not a grant or replacement for the writer claim."""
import copy
from datetime import datetime, timedelta, UTC
import hashlib
import unittest
from unittest.mock import Mock

from session_search.maxsim_dispatch import dispatch_refresh
from session_search.maxsim_neon_metadata import canonical_body
from test_maxsim_delta import plan_for


def body_sha(doc):
    return hashlib.sha256(canonical_body(doc).encode("ascii")).hexdigest()


def observation(target, previous, now):
    return {
        "observed_at": now.isoformat(),
        "target_generation": target["generation"],
        "target_plan_body_sha256": body_sha(target),
        "previous_generation": previous["generation"],
        "previous_plan_body_sha256": body_sha(previous),
        "previous_ready_verified": True,
        "writers": 0,
        "catalog": [{k: v for k, v in s.items() if k != "keys"} | {"state": "READY"}
                    for s in target["shards"]],
        "serving": {
            "status": "FOUND", "coverage": "COMPLETE_PROJECTION",
            "indexed_distinct": previous["source"]["distinct"],
            "source_shards": [{"shard_id": s["shard_id"], "generation_id": s["generation_id"]}
                              for s in previous["shards"]],
            "request_ref": "a" * 32,
        },
    }


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 13, tzinfo=UTC)
        self.old = plan_for(["one"])
        self.new = plan_for(["one", "two"], pin="b", accepted="two")
        self.launch = Mock(return_value={"status": "BUILDING"})

    def call(self, target, observed):
        return dispatch_refresh(target, target["plan_sha256"], self.old,
                                self.old["plan_sha256"], observed, self.launch,
                                max_batches=4, now=self.now)

    def test_unchanged_active_never_dispatches(self):
        result = self.call(self.old, observation(self.old, self.old, self.now))
        self.assertEqual(result["status"], "NO_DISPATCH")
        self.launch.assert_not_called()

    def test_changed_already_bound_calls_once_with_explicit_prior(self):
        result = self.call(self.new, observation(self.new, self.old, self.now))
        self.assertEqual(result["status"], "BUILDING")
        self.launch.assert_called_once_with(self.new["generation"], self.new["plan_sha256"],
                                            self.old["generation"], 4)

    def test_invalid_or_stale_observation_does_not_dispatch(self):
        baseline = observation(self.new, self.old, self.now)
        for key, value in (
            ("writers", 1), ("previous_ready_verified", False),
            ("target_plan_body_sha256", "0" * 64), ("catalog", []),
            ("observed_at", (self.now - timedelta(minutes=6)).isoformat()),
            ("observed_at", (self.now + timedelta(seconds=1)).isoformat()),
        ):
            with self.subTest(key=key):
                bad = copy.deepcopy(baseline)
                bad[key] = value
                with self.assertRaises(ValueError):
                    self.call(self.new, bad)
        self.launch.assert_not_called()

    def test_unchanged_without_valid_serving_is_not_a_clean_noop(self):
        obs = observation(self.old, self.old, self.now)
        obs["serving"]["indexed_distinct"] = 0
        with self.assertRaisesRegex(ValueError, "DISPATCH_SERVING"):
            self.call(self.old, obs)
        self.launch.assert_not_called()

    def test_cli_unchanged_does_not_construct_worker(self):
        import contextlib
        import io
        import json
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from session_search.maxsim_cli import main
        from session_search.semantic_generation import _digest

        observed = observation(self.old, self.old, datetime.now(UTC))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, value in (("plan.json", self.old), ("observed.json", observed)):
                path = root / name
                path.write_text(json.dumps(value))
                path.chmod(0o600)
            args = ["cloud-refresh-neon", "--source-plan", str(root / "plan.json"),
                    "--plan-sha256", self.old["plan_sha256"],
                    "--previous-plan", str(root / "plan.json"),
                    "--previous-plan-sha256", self.old["plan_sha256"],
                    "--owner-observation", str(root / "observed.json"),
                    "--observation-sha256", _digest(observed), "--max-batches", "1"]
            out = io.StringIO()
            with (patch.dict("os.environ", {}, clear=True),
                  patch("session_search.maxsim_cli.NeonMetadata") as store,
                  patch("session_search.maxsim_cli._index_from_env") as index,
                  patch("session_search.maxsim_cli._encoder_from_env") as encoder,
                  contextlib.redirect_stdout(out)):
                self.assertEqual(main(args), 0)
            self.assertEqual(json.loads(out.getvalue())["status"], "NO_DISPATCH")
            for backend in (store, index, encoder):
                backend.assert_not_called()

    def test_changed_dispatch_resumes_real_operator_with_only_new_encoding(self):
        from unittest.mock import patch
        import test_maxsim_cloud_refresh as fixtures
        from test_maxsim_neon_job import MemoryLedger
        from test_maxsim_operator import Encoder
        from session_search.maxsim_neon_job import run_job
        from session_search.maxsim_operator import _ready_record
        from session_search.maxsim_cloud_refresh import prepare_plan_from_corpus
        from session_search.shard_bundle import build_bundle

        f = fixtures.CloudRefreshTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        ledger = MemoryLedger()
        old = f.doc
        gen = old["generation"]
        ledger.records[f"maxsim-plan-{gen}.json"] = old
        run_job(ledger, gen, old["plan_sha256"], lambda _: f.readers,
                lambda: f.index, Encoder, max_batches=4)
        ledger.records[f"maxsim-ready-{gen}.json"] = _ready_record(
            ledger.records[f"maxsim-encoded-{gen}.json"])
        f.ingest("new", ["400"])
        bundle = f.inputs / "next.zip"
        manifest = build_bundle(f.corpus, provider="chatgpt", shard_id="chatgpt-0001",
                                output_path=bundle)
        pin = {k: manifest[k] for k in ("provider", "shard_id", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        new = prepare_plan_from_corpus(f.corpus, [pin], {"chatgpt-0001": bundle})
        target = new["generation"]
        ledger.records[f"maxsim-plan-{target}.json"] = new
        reader = fixtures.Reader(pin, ["100", "200", "300", "400"])
        encoder = Encoder()

        def launch(generation, digest, prior, batches):
            return run_job(ledger, generation, digest,
                           lambda _: {"chatgpt-0001": reader},
                           lambda: f.index, lambda: encoder,
                           previous_generation=prior, max_batches=batches, skip_ready=True)

        def dispatch(batches):
            return dispatch_refresh(new, new["plan_sha256"], old, old["plan_sha256"],
                                    observation(new, old, self.now), launch,
                                    max_batches=batches, now=self.now)
        with patch("session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
            self.assertEqual(dispatch(1)["status"], "BUILDING")
            self.assertEqual(dispatch(4)["status"], "STAGED_VERIFIED")
        self.assertEqual(encoder.encoded, ["400"])
        self.assertIsNone(ledger.writer)
        self.assertEqual(len(ledger.checkpoints(target)), 4)
        self.assertNotIn(f"maxsim-ready-{target}.json", ledger.records)

    def test_cli_changed_uses_explicit_prior_and_completion_guards(self):
        import contextlib
        import io
        import json
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from session_search.maxsim_cli import main
        from session_search.semantic_generation import _digest

        observed = observation(self.new, self.old, datetime.now(UTC))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, value in (("old.json", self.old), ("new.json", self.new),
                                ("observed.json", observed)):
                path = root / name
                path.write_text(json.dumps(value))
                path.chmod(0o600)
            args = ["cloud-refresh-neon", "--source-plan", str(root / "new.json"),
                    "--plan-sha256", self.new["plan_sha256"],
                    "--previous-plan", str(root / "old.json"),
                    "--previous-plan-sha256", self.old["plan_sha256"],
                    "--owner-observation", str(root / "observed.json"),
                    "--observation-sha256", _digest(observed), "--max-batches", "2"]
            out = io.StringIO()
            store = Mock()
            env = {"SESSION_SEARCH_MAXSIM_METADATA_URI": "synthetic",
                   "SESSION_SEARCH_MAXSIM_METADATA_DATABASE": "synthetic",
                   "SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION": "c" * 64}
            with (patch.dict("os.environ", env, clear=True),
                  patch("session_search.maxsim_cli.NeonMetadata", return_value=store),
                  patch("session_search.maxsim_cli.run_job", return_value={"status": "BUILDING"}) as worker,
                  contextlib.redirect_stdout(out)):
                self.assertEqual(main(args), 0)
            self.assertEqual(json.loads(out.getvalue())["status"], "BUILDING")
            self.assertEqual(worker.call_args.args[:3],
                             (store, self.new["generation"], self.new["plan_sha256"]))
            self.assertEqual(worker.call_args.kwargs, {
                "previous_generation": self.old["generation"], "max_batches": 2,
                "skip_ready": True, "skip_staged": True,
            })
