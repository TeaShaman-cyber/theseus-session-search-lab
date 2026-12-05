"""Private fixed-source semantic HTTP contract; no deployed service."""

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from session_search.maxsim_http import MaxSimApplication, MAX_BODY, make_application
import test_maxsim_operator as fixtures

TOKEN = "synthetic-test-token-not-for-production"
REF = "a" * 32


class HttpTest(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.OperatorTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        fixture.refresh()
        self.app = make_application(
            fixture.corpus, fixture.receipts, fixture.index, fixture.encoder, TOKEN
        )

    def invoke(self, payload=None, raw=None, **changes):
        if raw is None:
            raw = json.dumps(
                payload
                if payload is not None
                else {
                    "query": "question",
                    "limit": 2,
                    "request_ref": REF,
                }
            ).encode()
        env = {
            "REQUEST_METHOD": "POST",
            "PATH_INFO": "/v1/semantic-search",
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(raw)),
            "HTTP_AUTHORIZATION": "Bearer " + TOKEN,
            "wsgi.input": io.BytesIO(raw),
        }
        env.update(changes)
        response = []
        body = b"".join(
            self.app(
                env, lambda status, headers: response.append((status, dict(headers)))
            )
        )
        status, headers = response[0]
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(int(headers["Content-Length"]), len(body))
        return int(status.split()[0]), json.loads(body)

    def test_operator_search_preserves_router_ref_and_source_evidence(self):
        status, value = self.invoke()
        self.assertEqual(status, 200)
        self.assertEqual(value["request_ref"], REF)
        self.assertTrue(value["feedback_required"])
        self.assertEqual([g["text"] for g in value["groups"]], ["100", "200"])
        self.assertEqual(value["groups"][0]["occurrence_count"], 2)

    def test_refuse_unauthorized_or_out_of_contract_before_execution(self):
        self.app = MaxSimApplication(lambda _: self.fail("unexpected execution"), TOKEN)
        for changes, status in (
            ({"HTTP_AUTHORIZATION": ""}, 401),
            ({"PATH_INFO": "/other"}, 404),
            ({"REQUEST_METHOD": "GET"}, 405),
            ({"CONTENT_TYPE": "text/plain"}, 415),
            ({"CONTENT_LENGTH": str(MAX_BODY + 1)}, 413),
            ({"QUERY_STRING": "corpus=other"}, 400),
        ):
            self.assertEqual(self.invoke(**changes)[0], status)
        for extra in (
            {"corpus": "/other"},
            {"limit": 51},
            {"request_ref": "bad"},
            {"query": ""},
        ):
            self.assertEqual(
                self.invoke(
                    {"query": "question", "limit": 2, "request_ref": REF, **extra}
                )[0],
                400,
            )
        self.assertEqual(self.invoke(raw=b'{"query":"x","query":"y"}')[0], 400)

    def test_failure_is_sanitized(self):
        def fail(_):
            raise RuntimeError("private source detail")

        self.app = MaxSimApplication(fail, TOKEN)
        self.assertEqual(self.invoke(), (500, {"error": "SEMANTIC_SEARCH_FAILED"}))

    def test_response_correlation_required(self):
        self.app = MaxSimApplication(lambda _: {"request_ref": "b" * 32}, TOKEN)
        self.assertEqual(self.invoke(), (500, {"error": "SEMANTIC_SEARCH_FAILED"}))


class CandidateHttpTest(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.OperatorTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.refresh()
        self.fixture = fixture
        from session_search.neon_materializer import build_source_manifest
        from session_search.maxsim_source_roster import build_source_roster
        source = build_source_manifest(fixture.corpus, provider="chatgpt", shard_id="chatgpt-0001")
        self.roster = build_source_roster(fixture.corpus, fixture.receipts, [
            {"provider": "chatgpt", "shard_id": "chatgpt-0001", "state": "READY",
             "generation_id": source["generation_id"]},
        ])
        self.manifest = json.loads(next(fixture.receipts.glob("maxsim-encoded-*.json")).read_text())
        self.ready = json.loads(next(fixture.receipts.glob("maxsim-ready-*.json")).read_text())

    def app(self, **changes):
        from session_search.maxsim_http import make_candidate_application
        return make_candidate_application(
            changes.get("manifest", self.manifest), changes.get("ready", self.ready),
            changes.get("roster", self.roster), self.fixture.index,
            lambda query: self.fixture.encoder.encode([query], query=True)[0], TOKEN,
        )

    def test_candidate_route_needs_no_corpus_and_returns_only_bound_locators(self):
        self.app = self.app()
        code, result = HttpTest.invoke(self)
        self.assertEqual(code, 200)
        self.assertEqual(result["request_ref"], REF)
        self.assertEqual(result["roster_sha256"], self.roster["roster_sha256"])
        self.assertEqual(result["neon_shards"], self.roster["neon_shards"])
        self.assertEqual(result["distinct"], 2)
        self.assertEqual([len(c["locators"]) for c in result["candidates"]], [2, 1])
        self.assertNotIn('"100"', json.dumps(result))
        self.assertNotIn('"200"', json.dumps(result))
        self.assertEqual(HttpTest.invoke(self, HTTP_AUTHORIZATION="")[0], 401)

    def _binding_json(self):
        return json.dumps({
            "manifest": self.manifest, "ready": self.ready, "roster": self.roster,
        })

    def test_existing_embedding_runtime_serves_both_routes_with_one_model(self):
        self._assert_dual_route({"SESSION_SEARCH_MAXSIM_BINDING_JSON": self._binding_json()})

    def test_mounted_binding_file_serves_both_routes_with_one_model(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "binding.json"
            path.write_text(self._binding_json() + " " * 200000, encoding="utf-8")
            self._assert_dual_route({"SESSION_SEARCH_MAXSIM_BINDING_FILE": str(path)})

    def test_collection_binding_serves_both_routes_with_one_model(self):
        from unittest.mock import patch
        from session_search.semantic_generation import _digest
        binding = json.loads(self._binding_json())
        pin = _digest(binding)
        with patch("session_search.embedding_runtime.QdrantHTTPTransport") as transport:
            transport.return_value.return_value = {"config": {"metadata": {
                "theseus_binding_" + pin: binding,
            }}}
            self._assert_dual_route({"SESSION_SEARCH_MAXSIM_BINDING_SHA256": pin})
            transport.return_value.assert_called_once_with("GET", "", None)

    def _assert_dual_route(self, binding_env):
        from unittest.mock import patch
        from session_search.embedding_runtime import create_app
        from test_embedding_runtime import invoke, ENV
        from session_search.local_semantic import RECIPE
        from opentelemetry.trace import NoOpTracerProvider
        from opentelemetry.metrics import NoOpMeterProvider

        env = {
            **ENV, "SESSION_SEARCH_MAXSIM_TOKEN": TOKEN + "-search",
            "SESSION_SEARCH_MAXSIM_READ_KEY": "synthetic-read-key",
            "SESSION_SEARCH_MAXSIM_COLLECTION_URL": "https://qdrant.test/collections/synthetic",
            **binding_env,
        }
        with (
            patch("session_search.embedding_runtime.User2Encoder",
                  return_value=self.fixture.encoder) as model,
            patch("session_search.embedding_runtime.MaxSimIndex",
                  return_value=self.fixture.index),
            patch("session_search.embedding_runtime.telemetry_from_env") as telemetry,
            patch("session_search.embedding_runtime.atexit.register"),
        ):
            telemetry.return_value.tracer = NoOpTracerProvider().get_tracer("test")
            telemetry.return_value.meter = NoOpMeterProvider().get_meter("test")
            app = create_app(env)
            payload = {"query": "question", "limit": 2, "request_ref": REF}
            self.assertEqual(invoke(app, "/v1/semantic-search", "POST", payload, "Bearer " + TOKEN)[0], 401)
            code, result = invoke(app, "/v1/semantic-search", "POST", payload, "Bearer " + TOKEN + "-search")
            self.assertEqual(code, 200)
            self.assertEqual(len(result["candidates"]), 2)
            payload = {"recipe": RECIPE, "kind": "query", "texts": ["question"]}
            self.assertEqual(invoke(app, "/v1/embeddings", "POST", payload, "Bearer " + TOKEN)[0], 200)
            model.assert_called_once()

    def test_refuses_changed_binding_and_ready_pair_before_search(self):
        for changes in [
            {"ready": {**self.ready, "manifest_sha": "b" * 64}},
            {"roster": {**self.roster, "occurrence_count": 1}},
        ]:
            with self.assertRaises(ValueError):
                self.app(**changes)
