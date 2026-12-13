"""Owner preparation composes canonical qualification and metadata delta."""
import contextlib
import io
import json
from unittest import TestCase
from unittest.mock import patch

from session_search.maxsim_cli import main
from session_search.maxsim_cloud_refresh import prepare_plan_from_corpus
from session_search.semantic_generation import _digest
from session_search.shard_bundle import build_bundle
import test_maxsim_cloud_refresh as fixtures


class OwnerPrepareTest(TestCase):
    def setUp(self):
        f = fixtures.CloudRefreshTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f = f
        self.outdir = f.root / "plans"
        self.catalog = f.inputs / "catalog.json"
        self.previous = f.inputs / "previous.json"
        self.bundle = f.inputs / "source.zip"
        self.write(self.previous, f.doc)
        self.set_catalog(f.doc)

    def write(self, path, doc):
        path.write_text(json.dumps(doc))
        path.chmod(0o600)

    def set_catalog(self, doc):
        self.catalog_doc = {"shards": [
            {k: v for k, v in shard.items() if k != "keys"} | {"state": "READY"}
            for shard in doc["shards"]
        ]}
        self.write(self.catalog, self.catalog_doc)

    def invoke(self, *, extra=(), catalog_sha=None, explicit_corpus=True):
        out, err = io.StringIO(), io.StringIO()
        args = (["--corpus", str(self.f.corpus)] if explicit_corpus else []) + [
                "cloud-plan-prepare",
                "--ready-catalog", str(self.catalog),
                "--catalog-sha256", catalog_sha or _digest(self.catalog_doc),
                "--bundle", "chatgpt-0001=" + str(self.bundle),
                "--previous-plan", str(self.previous),
                "--previous-plan-sha256", self.f.doc["plan_sha256"],
                "--output-dir", str(self.outdir), *extra]
        with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(err),
              patch("session_search.maxsim_cli._index_from_env") as index,
              patch("session_search.maxsim_cli._encoder_from_env") as encoder,
              patch("session_search.maxsim_cli.NeonMetadata") as store):
            rc = main(args)
        index.assert_not_called()
        encoder.assert_not_called()
        store.assert_not_called()
        return rc, out.getvalue(), err.getvalue()

    def test_exact_unchanged_plan_and_idempotent_private_output(self):
        for created in (True, False):
            rc, out, err = self.invoke()
            self.assertEqual((rc, err), (0, ""))
            result = json.loads(out)
            self.assertEqual(result["status"], "UNCHANGED_PLAN")
            self.assertEqual(result["plan_sha256"], self.f.doc["plan_sha256"])
            self.assertIs(result["plan_created"], created)
            self.assertNotIn(self.f.doc["shards"][0]["keys"][0], out)
        path = self.outdir / ("maxsim-plan-" + self.f.doc["generation"] + ".json")
        self.assertEqual(json.loads(path.read_text()), self.f.doc)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_changed_source_returns_exact_delta_and_new_plan(self):
        self.f.ingest("new", ["400", "100"])
        self.bundle = self.f.inputs / "next.zip"
        manifest = build_bundle(self.f.corpus, provider="chatgpt", shard_id="chatgpt-0001",
                                output_path=self.bundle)
        pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
        pin["state"] = "READY"
        doc = prepare_plan_from_corpus(self.f.corpus, [pin], {"chatgpt-0001": self.bundle})
        self.set_catalog(doc)
        rc, out, err = self.invoke()
        self.assertEqual((rc, err), (0, ""))
        result = json.loads(out)
        self.assertEqual(result["status"], "REFRESH_REQUIRED")
        self.assertEqual((result["shared"], result["new"], result["occurrence_delta"]), (3, 1, 2))
        path = self.outdir / ("maxsim-plan-" + doc["generation"] + ".json")
        self.assertEqual(json.loads(path.read_text()), doc)

    def test_bad_catalog_digest_duplicate_bundle_and_stale_source_fail_before_output(self):
        cases = [{"catalog_sha": "0"*64},
                 {"extra": ["--bundle", "chatgpt-0001=" + str(self.bundle)]}]
        for kw in cases:
            rc, out, err = self.invoke(**kw)
            self.assertEqual(rc, 1)
            self.assertEqual(out, "")
            self.assertFalse(self.outdir.exists())
        self.f.ingest("later", ["400"])
        rc, out, err = self.invoke()
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertTrue(err)
        self.assertFalse(self.outdir.exists())

    def test_explicit_corpus_and_independent_previous_digest_are_required(self):
        for kwargs, expected in (
            ({"explicit_corpus": False}, "CLOUD_PREPARE_EXPLICIT_CORPUS"),
            ({"extra": ["--previous-plan-sha256", "0" * 64]}, "CLOUD_PLAN_DIGEST"),
        ):
            rc, out, err = self.invoke(**kwargs)
            self.assertEqual(rc, 1)
            self.assertEqual(out, "")
            self.assertIn(expected, err)
            self.assertFalse(self.outdir.exists())

    def test_existing_conflicting_output_is_never_replaced(self):
        self.outdir.mkdir(mode=0o700)
        dest = self.outdir / ("maxsim-plan-" + self.f.doc["generation"] + ".json")
        self.write(dest, {"different": True})
        rc, out, err = self.invoke()
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("SEMANTIC_RECEIPT_CONFLICT", err)
        self.assertEqual(json.loads(dest.read_text()), {"different": True})
