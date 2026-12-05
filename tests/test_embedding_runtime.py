"""Production embedding factory: readiness only after verified model load."""

import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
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


class BindingConfigTest(unittest.TestCase):
    def load(self, **env):
        from session_search.embedding_runtime import _load_semantic_binding
        return _load_semantic_binding(env)

    def test_disabled_and_legacy_inline_binding(self):
        self.assertIsNone(self.load())
        raw = '{"manifest":{},"ready":{},"roster":{}}'
        self.assertEqual(self.load(SESSION_SEARCH_MAXSIM_BINDING_JSON=raw), json.loads(raw))

    def test_large_file_binding_beyond_linux_environment_limit(self):
        raw = '{"manifest":{},"ready":{},"roster":{}}' + " " * 200000
        with TemporaryDirectory() as directory:
            path = Path(directory) / "binding.json"
            path.write_text(raw, encoding="utf-8")
            self.assertEqual(
                self.load(SESSION_SEARCH_MAXSIM_BINDING_FILE=str(path)),
                json.loads(raw),
            )
            with self.assertRaisesRegex(ValueError, "MAXSIM_BINDING_CONFIG"):
                self.load(SESSION_SEARCH_MAXSIM_BINDING_JSON=raw)

    def test_binding_file_rejects_bad_inputs(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "binding.json"
            for raw in (b"", b"\xff", b"{}", b'{"manifest":{},"manifest":{},"ready":{},"roster":{}}'):
                with self.subTest(size=len(raw)):
                    path.write_bytes(raw)
                    with self.assertRaisesRegex(ValueError, "MAXSIM_BINDING_CONFIG"):
                        self.load(SESSION_SEARCH_MAXSIM_BINDING_FILE=str(path))
            for invalid in ("", directory, str(path) + ".missing"):
                with self.assertRaisesRegex(ValueError, "MAXSIM_BINDING_CONFIG"):
                    self.load(SESSION_SEARCH_MAXSIM_BINDING_FILE=invalid)

    def test_exact_binding_size_boundaries(self):
        raw = '{"manifest":{},"ready":{},"roster":{}}'
        expected = json.loads(raw)
        inline = raw.ljust(120 * 1024)
        self.assertEqual(self.load(SESSION_SEARCH_MAXSIM_BINDING_JSON=inline), expected)
        with self.assertRaisesRegex(ValueError, "MAXSIM_BINDING_CONFIG"):
            self.load(SESSION_SEARCH_MAXSIM_BINDING_JSON=inline + " ")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "binding.json"
            file_text = raw.ljust(1048576)
            path.write_text(file_text, encoding="utf-8")
            self.assertEqual(self.load(SESSION_SEARCH_MAXSIM_BINDING_FILE=str(path)), expected)
            path.write_text(file_text + " ", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "MAXSIM_BINDING_CONFIG"):
                self.load(SESSION_SEARCH_MAXSIM_BINDING_FILE=str(path))

    def test_conflicting_sources_rejected(self):
        with self.assertRaisesRegex(ValueError, "MAXSIM_BINDING_CONFIG"):
            self.load(SESSION_SEARCH_MAXSIM_BINDING_JSON="{}",
                      SESSION_SEARCH_MAXSIM_BINDING_FILE="/unused")

    def test_file_mount_symlink_and_fifo(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "binding.json"
            raw = '{"manifest":{},"ready":{},"roster":{}}'
            path.write_text(raw, encoding="utf-8")
            link = path.with_suffix(".link")
            link.symlink_to(path)
            self.assertEqual(self.load(SESSION_SEARCH_MAXSIM_BINDING_FILE=str(link)),
                             json.loads(raw))
            fifo = path.with_suffix(".fifo")
            os.mkfifo(fifo)
            with self.assertRaisesRegex(ValueError, "MAXSIM_BINDING_CONFIG"):
                self.load(SESSION_SEARCH_MAXSIM_BINDING_FILE=str(fifo))


class CollectionBindingTest(unittest.TestCase):
    def setUp(self):
        from session_search.semantic_generation import _digest
        self.binding = {"manifest": {}, "ready": {}, "roster": {}}
        self.pin = _digest(self.binding)
        self.env = {"SESSION_SEARCH_MAXSIM_BINDING_SHA256": self.pin}
        self.info = {"config": {"metadata": {
            "theseus_binding_" + self.pin: self.binding,
        }}}

    def load(self, env=None, info=None):
        from session_search.embedding_runtime import _load_semantic_binding
        reader = lambda method, path, body: self.info if info is None else info
        return _load_semantic_binding(self.env if env is None else env, reader)

    def test_collection_binding_uses_exact_pin(self):
        self.assertEqual(self.load(), self.binding)

    def test_missing_or_tampered_binding_fails_closed(self):
        for info in ({}, {"config": {"metadata": {}}}, {"config": {"metadata": {
            "theseus_binding_" + self.pin: {**self.binding, "ready": {"changed": True}},
        }}}):
            with self.subTest(info=info), self.assertRaisesRegex(ValueError, "MAXSIM_BINDING"):
                self.load(info=info)

    def test_conflicting_sources_and_invalid_pin_do_not_read_collection(self):
        from session_search.embedding_runtime import _load_semantic_binding
        for env in (
            {**self.env, "SESSION_SEARCH_MAXSIM_BINDING_JSON": "{}"},
            {**self.env, "SESSION_SEARCH_MAXSIM_BINDING_FILE": "/unused"},
            {"SESSION_SEARCH_MAXSIM_BINDING_SHA256": ""},
            {"SESSION_SEARCH_MAXSIM_BINDING_SHA256": "bad"},
        ):
            with self.subTest(env=env), self.assertRaisesRegex(ValueError, "MAXSIM_BINDING"):
                _load_semantic_binding(env, lambda *args: self.fail("unexpected network read"))

    def test_collection_size_limit(self):
        from session_search.semantic_generation import _digest
        binding = {**self.binding, "roster": {"padding": "x" * 1048576}}
        pin = _digest(binding)
        with self.assertRaisesRegex(ValueError, "MAXSIM_BINDING"):
            self.load({"SESSION_SEARCH_MAXSIM_BINDING_SHA256": pin},
                      {"config": {"metadata": {"theseus_binding_" + pin: binding}}})
