"""Production embedding factory: readiness only after verified model load."""

import io
import json
import unittest
from unittest.mock import patch

from session_search.embedding_runtime import create_app
from session_search.local_semantic import RECIPE

TOKEN = "synthetic-test-token-not-for-production"
ENV = {"SESSION_SEARCH_EMBEDDING_TOKEN": TOKEN, "SESSION_SEARCH_LOCAL_MODEL": "/model"}


def invoke(app, path, method, payload=None, auth="", query=""):
    raw = b"" if payload is None else json.dumps(payload).encode()
    env = {
        "PATH_INFO": path,
        "REQUEST_METHOD": method,
        "QUERY_STRING": query,
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(raw)),
        "HTTP_AUTHORIZATION": auth,
        "wsgi.input": io.BytesIO(raw),
    }
    observed = []
    data = b"".join(app(env, lambda status, headers: observed.append(status)))
    return int(observed[0].split()[0]), json.loads(data)


class RuntimeTest(unittest.TestCase):
    def test_missing_credential_refused_before_model_or_telemetry(self):
        with (
            patch("session_search.embedding_runtime.User2Encoder") as model,
            patch("session_search.embedding_runtime.telemetry_from_env") as telemetry,
        ):
            for env in ({}, {**ENV, "SESSION_SEARCH_EMBEDDING_TOKEN": "short"}):
                with self.assertRaises(ValueError):
                    create_app(env)
            model.assert_not_called()
            telemetry.assert_not_called()

    def test_ready_health_and_authenticated_encode(self):
        with (
            patch("session_search.embedding_runtime.User2Encoder") as model,
            patch("session_search.embedding_runtime.telemetry_from_env") as telemetry,
            patch("session_search.embedding_runtime.atexit.register") as register,
        ):
            model.return_value.encode.return_value = [[1.0] + [0.0] * 383]
            from opentelemetry.trace import NoOpTracerProvider
            from opentelemetry.metrics import NoOpMeterProvider

            telemetry.return_value.tracer = NoOpTracerProvider().get_tracer("test")
            telemetry.return_value.meter = NoOpMeterProvider().get_meter("test")
            app = create_app(ENV)
            telemetry.assert_called_once_with(backend="azure")
            model.assert_called_once()
            register.assert_called_once_with(telemetry.return_value.shutdown)
            self.assertEqual(invoke(app, "/health", "GET"), (200, {"status": "READY"}))
            for path, method, query in [
                ("/health", "POST", ""),
                ("/health", "GET", "probe=1"),
                ("/other", "GET", ""),
            ]:
                self.assertEqual(invoke(app, path, method, query=query)[0], 401)
            payload = {"recipe": RECIPE, "kind": "query", "texts": ["synthetic"]}
            self.assertEqual(invoke(app, "/v1/embeddings", "POST", payload)[0], 401)
            model.return_value.encode.assert_not_called()
            status, result = invoke(
                app, "/v1/embeddings", "POST", payload, "Bearer " + TOKEN
            )
            self.assertEqual(status, 200)
            self.assertEqual(result["vectors"], [[1.0] + [0.0] * 383])

    def test_failed_load_never_reports_ready_and_closes_telemetry(self):
        with (
            patch(
                "session_search.embedding_runtime.User2Encoder",
                side_effect=ValueError("load"),
            ) as model,
            patch("session_search.embedding_runtime.telemetry_from_env") as factory,
        ):
            from opentelemetry.trace import NoOpTracerProvider
            from opentelemetry.metrics import NoOpMeterProvider

            factory.return_value.tracer = NoOpTracerProvider().get_tracer("test")
            factory.return_value.meter = NoOpMeterProvider().get_meter("test")
            with self.assertRaises(ValueError):
                create_app(ENV)
            model.assert_called_once()
            factory.return_value.shutdown.assert_called_once()
