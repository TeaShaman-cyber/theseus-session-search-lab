"""Private fixed-source semantic HTTP contract; no deployed service."""

import io
import json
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
