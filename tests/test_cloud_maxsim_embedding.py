"""Existing embedding boundary carries complete MaxSim windows, never head-only."""

import json
import unittest

from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider

from session_search.embedding_service import EmbeddingService
from session_search.local_semantic import RECIPE
from session_search.user2_windows import WINDOW_RECIPE
from session_search.semantic_transport import EmbeddingHTTPClient
from session_search.remote_user2 import RemoteUser2Encoder
import test_embedding_http as http_fixture
from test_embedding_http import TOKEN
from test_semantic_transport import FakeOpener, FakeResponse, vector
from test_maxsim_operator import Encoder


def payload():
    return {"recipe": WINDOW_RECIPE, "kind": "document", "texts": ["100"]}


def response():
    return {
        "recipe": WINDOW_RECIPE,
        "token_count": 1,
        "windows": [{"start": 0, "end": 1, "vector": vector()}],
    }


class CloudWindowsTest(unittest.TestCase):
    def test_existing_http_route_supports_explicit_window_recipe(self):
        fixture = http_fixture.EmbeddingHTTPTest()
        fixture.setUp()
        from session_search.embedding_http import EmbeddingApplication

        fixture.app = EmbeddingApplication(lambda *a, **k: response(), TOKEN)
        self.assertEqual(
            fixture.request(json.dumps(payload()).encode()), (200, response())
        )
        bad = {**payload(), "kind": "query"}
        self.assertEqual(fixture.request(json.dumps(bad).encode())[0], 400)

    def test_service_checks_complete_stream(self):
        encoder = Encoder()
        service = EmbeddingService(
            lambda: encoder,
            NoOpTracerProvider().get_tracer("test"),
            NoOpMeterProvider().get_meter("test"),
        )
        result = service.execute(payload())
        self.assertEqual(result["recipe"], WINDOW_RECIPE)
        self.assertEqual(result["token_count"], 1)
        self.assertEqual(len(result["windows"]), 1)
        encoder.encode_window_stream = lambda _: (WINDOW_RECIPE, iter([]))
        with self.assertRaises(ValueError):
            service.execute(payload())

    def test_remote_adapter_uses_existing_transport_and_independent_tokenizer(self):
        opener = FakeOpener(
            [
                FakeResponse(response()),
                FakeResponse({"recipe": RECIPE, "vectors": [vector()]}),
            ]
        )
        client = EmbeddingHTTPClient(
            "https://embed.example/v1/embeddings", TOKEN, opener=opener
        )
        encoder = RemoteUser2Encoder(client, Encoder().tokenizer)
        recipe, rows = encoder.encode_window_stream("100")
        self.assertEqual(recipe, WINDOW_RECIPE)
        self.assertEqual(list(rows), response()["windows"])
        self.assertEqual(encoder.encode(["question"], query=True), [vector()])
        self.assertEqual(json.loads(opener.calls[0][0].data), payload())
        self.assertEqual(json.loads(opener.calls[1][0].data)["recipe"], RECIPE)

    def test_remote_refuses_shortened_or_invalid_window_roster(self):
        shortened = {
            "recipe": WINDOW_RECIPE,
            "token_count": 0,
            "windows": [{"start": 0, "end": 0, "vector": vector()}],
        }
        for result in (
            shortened,
            {**response(), "windows": []},
            {**response(), "recipe": RECIPE},
        ):
            client = EmbeddingHTTPClient(
                "https://embed.example/v1/embeddings",
                TOKEN,
                opener=FakeOpener([FakeResponse(result)]),
            )
            with self.assertRaises(ValueError):
                RemoteUser2Encoder(client, Encoder().tokenizer).encode_window_stream(
                    "100"
                )


class CloudCLIConfigTest(unittest.TestCase):
    def test_explicit_http_backend_does_not_load_local_model(self):
        from unittest.mock import patch
        from session_search.maxsim_cli import _encoder_from_env

        with (
            patch.dict(
                "os.environ",
                {
                    "SESSION_SEARCH_EMBEDDING_MODE": "http",
                    "SESSION_SEARCH_EMBEDDING_URL": "https://embed.example/v1/embeddings",
                    "SESSION_SEARCH_EMBEDDING_TOKEN": TOKEN,
                    "SESSION_SEARCH_TOKENIZER_DIR": "/unused-test-tokenizer",
                },
                clear=True,
            ),
            patch(
                "session_search.remote_user2.load_tokenizer",
                return_value=Encoder().tokenizer,
            ),
            patch("session_search.local_user2.User2Encoder") as local,
        ):
            self.assertIsInstance(_encoder_from_env(), RemoteUser2Encoder)
            local.assert_not_called()

    def test_unknown_backend_refused(self):
        from unittest.mock import patch
        from session_search.maxsim_cli import _encoder_from_env

        with patch.dict(
            "os.environ", {"SESSION_SEARCH_EMBEDDING_MODE": "wrong"}, clear=True
        ):
            with self.assertRaisesRegex(ValueError, "ENCODER_BACKEND_INVALID"):
                _encoder_from_env()
