import gzip
import io
import json
import threading
import os
import time
import unittest
from unittest import mock
from wsgiref.simple_server import WSGIRequestHandler, make_server
from urllib.error import HTTPError

from session_search.embedding_http import EmbeddingApplication
from session_search.embedding_service import EmbeddingService
from session_search.local_semantic import RECIPE
from session_search.semantic_transport import EmbeddingHTTPClient, QdrantHTTPTransport
from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider


class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):
        pass


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.status = status

    def read(self, size=-1):
        return self.payload if size < 0 else self.payload[:size]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def open(self, request, timeout):
        self.calls.append((request, timeout))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def vector():
    return [1.0] + [0.0] * 383


class SemanticTransportTest(unittest.TestCase):
    def test_qdrant_transport_binds_collection_and_optional_secret_header(self):
        opener = FakeOpener([
            FakeResponse({'status': 'ok', 'result': {'config': 'synthetic'}}),
            FakeResponse({'status': 'ok', 'result': {'status': 'completed'}}),
        ])
        transport = QdrantHTTPTransport(
            'https://qdrant.example/collections/demo',
            api_key='secret-qdrant-key',
            opener=opener,
            timeout=7,
        )
        self.assertEqual(transport('GET', '', None), {'config': 'synthetic'})
        self.assertEqual(
            transport('PUT', '/points?wait=true', {'points': []}),
            {'status': 'completed'},
        )
        first, second = [call[0] for call in opener.calls]
        self.assertEqual(first.full_url, 'https://qdrant.example/collections/demo')
        self.assertEqual(first.get_method(), 'GET')
        self.assertEqual(second.full_url, 'https://qdrant.example/collections/demo/points?wait=true')
        self.assertEqual(second.get_method(), 'PUT')
        self.assertEqual(second.headers['Api-key'], 'secret-qdrant-key')
        self.assertEqual(json.loads(second.data), {'points': []})
        self.assertTrue(all(0 < call[1] <= 7 for call in opener.calls))

    def test_qdrant_gzip_response_preserves_exact_result(self):
        payload = {"status": "ok", "result": [{"vector": vector()}]}
        response = FakeResponse(gzip.compress(json.dumps(payload).encode()))
        response.headers = {"Content-Encoding": "gzip"}
        opener = FakeOpener([response])
        transport = QdrantHTTPTransport("https://qdrant.example/collections/demo", opener=opener)
        self.assertEqual(transport("POST", "/points", {"ids": []}), payload["result"])
        self.assertEqual(opener.calls[0][0].get_header("Accept-encoding"), "gzip")

    def test_qdrant_gzip_streaming_response(self):
        payload = {"status": "ok", "result": {"value": "a" * 10000}}
        class Stream(io.BytesIO):
            headers = {"Content-Encoding": "gzip"}
            def read1(self, size=-1):
                return self.read(min(17, size))
        response = Stream(gzip.compress(json.dumps(payload).encode()))
        transport = QdrantHTTPTransport("https://qdrant.example/collections/demo",
                                       opener=FakeOpener([response]))
        self.assertEqual(transport("GET", "", None), payload["result"])

    def test_qdrant_rejects_oversized_decoded_response(self):
        from session_search.semantic_transport import MAX_HTTP_RESPONSE
        response = FakeResponse(gzip.compress(b"x" * (MAX_HTTP_RESPONSE + 1)))
        response.headers = {"Content-Encoding": "gzip"}
        transport = QdrantHTTPTransport("https://qdrant.example/collections/demo",
                                       opener=FakeOpener([response]))
        with self.assertRaisesRegex(RuntimeError, "^QDRANT_HTTP_RESPONSE_LIMIT$"):
            transport("GET", "", None)

    def test_qdrant_accepts_case_insensitive_content_coding(self):
        for coding in ("GZip", "IDENTITY"):
            with self.subTest(coding=coding):
                raw = b'{"status":"ok","result":1}'
                response = FakeResponse(gzip.compress(raw) if coding == "GZip" else raw)
                response.headers = {"Content-Encoding": coding}
                transport = QdrantHTTPTransport("https://qdrant.example/collections/demo",
                                               opener=FakeOpener([response]))
                self.assertEqual(transport("GET", "", None), 1)

    def test_qdrant_wire_limit_is_retained_with_compression(self):
        from session_search.semantic_transport import MAX_HTTP_RESPONSE
        response = FakeResponse(b"x" * (MAX_HTTP_RESPONSE + 1))
        response.headers = {"Content-Encoding": "gzip"}
        transport = QdrantHTTPTransport("https://qdrant.example/collections/demo",
                                       opener=FakeOpener([response]))
        with self.assertRaisesRegex(RuntimeError, "^QDRANT_HTTP_RESPONSE_LIMIT$"):
            transport("GET", "", None)

    def test_qdrant_rejects_invalid_gzip_members(self):
        valid = gzip.compress(b'{"status":"ok","result":1}')
        corrupt = valid[:-5] + bytes([valid[-5] ^ 1]) + valid[-4:]
        for raw in (b"not gzip", valid[:-1], corrupt, valid + b"trailing", valid + valid):
            with self.subTest(length=len(raw)):
                response = FakeResponse(raw)
                response.headers = {"Content-Encoding": "gzip"}
                transport = QdrantHTTPTransport("https://qdrant.example/collections/demo",
                                               opener=FakeOpener([response]))
                with self.assertRaisesRegex(RuntimeError, "^QDRANT_HTTP_RESPONSE_ENCODING$"):
                    transport("GET", "", None)

    def test_qdrant_rejects_unsupported_encoding(self):
        response = FakeResponse({"status": "ok", "result": 1})
        response.headers = {"Content-Encoding": "br"}
        transport = QdrantHTTPTransport("https://qdrant.example/collections/demo",
                                       opener=FakeOpener([response]))
        with self.assertRaisesRegex(RuntimeError, "^QDRANT_HTTP_RESPONSE_ENCODING$"):
            transport("GET", "", None)

    def test_embedding_does_not_negotiate_qdrant_compression(self):
        response = FakeResponse(gzip.compress(json.dumps(
            {"recipe": RECIPE, "vectors": [vector()]}).encode()))
        response.headers = {"Content-Encoding": "gzip"}
        opener = FakeOpener([response])
        client = EmbeddingHTTPClient("https://embed.example/v1/embeddings",
                                     "a" * 40, opener=opener)
        with self.assertRaisesRegex(RuntimeError, "^EMBEDDING_HTTP_RESPONSE_ENCODING$"):
            client.execute({"recipe": RECIPE, "kind": "query", "texts": ["test"]})
        self.assertIsNone(opener.calls[0][0].get_header("Accept-encoding"))

    def test_qdrant_transport_rejects_unscoped_or_unsafe_endpoint_and_path(self):
        bad = [
            'http://qdrant.example/collections/demo',
            'https://user:pass@qdrant.example/collections/demo',
            'https://qdrant.example/collections/demo?x=1',
            'https://qdrant.example/',
            'https://qdrant.example/collections/demo/extra',
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'QDRANT_URL'):
                QdrantHTTPTransport(value)
        transport = QdrantHTTPTransport(
            'https://qdrant.example/collections/demo',
            opener=FakeOpener([]),
        )
        for path in ('../other', '//evil.example/x', '/../../x', '/x#fragment'):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'QDRANT_PATH'):
                transport('GET', path, None)

    def test_qdrant_failures_are_sanitized_and_never_echo_body_or_secret(self):
        secret = 'never-print-this-qdrant-secret'
        error = HTTPError(
            'https://qdrant.example/collections/demo',
            403,
            'forbidden',
            {},
            io.BytesIO((secret + ' server detail').encode()),
        )
        transport = QdrantHTTPTransport(
            'https://qdrant.example/collections/demo',
            api_key=secret,
            opener=FakeOpener([error]),
        )
        with self.assertRaisesRegex(RuntimeError, '^QDRANT_HTTP_403$') as caught:
            transport('GET', '', None)
        self.assertNotIn(secret, str(caught.exception))

    def test_embedding_client_posts_fixed_contract_with_bearer_and_traceparent(self):
        token = 't' * 40
        opener = FakeOpener([
            FakeResponse({'recipe': RECIPE, 'vectors': [vector(), vector()]})
        ])
        client = EmbeddingHTTPClient(
            'https://embed.example/v1/embeddings',
            token,
            opener=opener,
            timeout=9,
        )
        payload = {'recipe': RECIPE, 'kind': 'document', 'texts': ['a', 'b']}
        result = client.execute(
            payload,
            traceparent='00-' + 'a' * 32 + '-' + 'b' * 16 + '-01',
        )
        self.assertEqual(result, {'recipe': RECIPE, 'vectors': [vector(), vector()]})
        request, timeout = opener.calls[0]
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 9)
        self.assertEqual(request.full_url, 'https://embed.example/v1/embeddings')
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(request.headers['Authorization'], 'Bearer ' + token)
        self.assertEqual(request.headers['Content-type'], 'application/json')
        self.assertEqual(
            request.headers['Traceparent'],
            '00-' + 'a' * 32 + '-' + 'b' * 16 + '-01',
        )
        self.assertEqual(json.loads(request.data), payload)

    def test_embedding_client_accepts_worst_case_json_escaping_within_text_contract(self):
        from session_search.embedding_service import MAX_BYTES

        text = '\x00' * MAX_BYTES
        opener = FakeOpener([
            FakeResponse({'recipe': RECIPE, 'vectors': [vector()]})
        ])
        client = EmbeddingHTTPClient(
            'https://embed.example/v1/embeddings',
            'w' * 40,
            opener=opener,
        )
        result = client.execute({'recipe': RECIPE, 'kind': 'document', 'texts': [text]})
        self.assertEqual(len(result['vectors']), 1)
        self.assertGreater(len(opener.calls[0][0].data), 4_000_000)

    def test_embedding_client_validates_response_and_sanitizes_remote_failures(self):
        token = 'z' * 40
        malformed = FakeOpener([
            FakeResponse({'recipe': RECIPE, 'vectors': [[0.0] * 384]})
        ])
        client = EmbeddingHTTPClient(
            'https://embed.example/v1/embeddings', token, opener=malformed
        )
        with self.assertRaisesRegex(ValueError, 'VECTOR_ROSTER'):
            client.execute({'recipe': RECIPE, 'kind': 'query', 'texts': ['a', 'b']})

        remote_secret = token + '-remote-body'
        error = HTTPError(
            'https://embed.example/v1/embeddings',
            401,
            'unauthorized',
            {},
            io.BytesIO(remote_secret.encode()),
        )
        client = EmbeddingHTTPClient(
            'https://embed.example/v1/embeddings',
            token,
            opener=FakeOpener([error]),
        )
        with self.assertRaisesRegex(RuntimeError, '^EMBEDDING_HTTP_401$') as caught:
            client.execute({'recipe': RECIPE, 'kind': 'query', 'texts': ['a']})
        self.assertNotIn(token, str(caught.exception))

    def test_http_adapter_matches_local_embedding_contract_exactly(self):
        class FrozenEncoder:
            def encode(self, texts, *, query):
                base = 1 if query else 0
                return [
                    [1.0 if i == (base + n) % 384 else 0.0 for i in range(384)]
                    for n, _ in enumerate(texts)
                ]

        service = EmbeddingService(
            FrozenEncoder,
            NoOpTracerProvider().get_tracer('equivalence'),
            NoOpMeterProvider().get_meter('equivalence'),
        )
        token = 'e' * 40
        app = EmbeddingApplication(service.execute, token)
        server = make_server('127.0.0.1', 0, app, handler_class=QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

        payload = {
            'recipe': RECIPE,
            'kind': 'document',
            'texts': ['frozen alpha', 'frozen beta'],
        }
        local = service.execute(payload)
        remote = EmbeddingHTTPClient(
            f'http://127.0.0.1:{server.server_port}/v1/embeddings',
            token,
        ).execute(payload)
        self.assertEqual(remote, local)

    def test_loopback_embedding_client_bypasses_environment_proxy(self):
        token = 'p' * 40
        app = EmbeddingApplication(
            EmbeddingService(
                lambda: type('Encoder', (), {
                    'encode': lambda self, texts, query: [vector() for _ in texts]
                })(),
                NoOpTracerProvider().get_tracer('proxy-test'),
                NoOpMeterProvider().get_meter('proxy-test'),
            ).execute,
            token,
        )
        server = make_server('127.0.0.1', 0, app, handler_class=QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

        endpoint = f'http://127.0.0.1:{server.server_port}/v1/embeddings'
        with mock.patch.dict(
            os.environ,
            {'HTTP_PROXY': 'http://127.0.0.1:1', 'NO_PROXY': ''},
            clear=False,
        ):
            result = EmbeddingHTTPClient(endpoint, token, timeout=2).execute(
                {'recipe': RECIPE, 'kind': 'query', 'texts': ['proxy-safe']}
            )
        self.assertEqual(len(result['vectors']), 1)

    def test_timed_out_qdrant_write_has_no_inflight_worker_after_return(self):
        class BlockingOpen:
            def __init__(self):
                self.active = False

            def open(self, request, timeout):
                self.active = True
                try:
                    time.sleep(1.5)
                    return FakeResponse({'status': 'ok', 'result': {'status': 'completed'}})
                finally:
                    self.active = False

        opener = BlockingOpen()
        transport = QdrantHTTPTransport(
            'https://qdrant.example/collections/demo',
            opener=opener,
            timeout=1,
        )
        with self.assertRaisesRegex(RuntimeError, '^QDRANT_HTTP_TRANSPORT$'):
            transport('PUT', '/points?wait=true', {'points': []})
        self.assertFalse(opener.active)

    def test_embedding_deadline_starts_before_response_headers_arrive(self):
        class SlowOpen:
            def open(self, request, timeout):
                time.sleep(1.5)
                return FakeResponse({'recipe': RECIPE, 'vectors': [vector()]})

        client = EmbeddingHTTPClient(
            'https://embed.example/v1/embeddings',
            'h' * 40,
            opener=SlowOpen(),
            timeout=1,
        )
        started = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, '^EMBEDDING_HTTP_TRANSPORT$'):
            client.execute({'recipe': RECIPE, 'kind': 'query', 'texts': ['a']})
        self.assertLess(time.monotonic() - started, 1.3)

    def test_embedding_response_read_has_total_deadline(self):
        class SlowSocket:
            def __init__(self):
                self.timeout = None

            def settimeout(self, value):
                self.timeout = value

        class SlowResponse:
            def __init__(self):
                self.socket = SlowSocket()
                self.fp = type('FP', (), {
                    'raw': type('Raw', (), {'_sock': self.socket})()
                })()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                if self.socket.timeout is None:
                    time.sleep(1.5)
                    return b'{}'
                time.sleep(min(self.socket.timeout + 0.02, 1.5))
                raise TimeoutError('synthetic total read deadline')

            def close(self):
                pass

        client = EmbeddingHTTPClient(
            'https://embed.example/v1/embeddings',
            'd' * 40,
            opener=FakeOpener([SlowResponse()]),
            timeout=1,
        )
        started = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, '^EMBEDDING_HTTP_TRANSPORT$'):
            client.execute({'recipe': RECIPE, 'kind': 'query', 'texts': ['a']})
        self.assertLess(time.monotonic() - started, 1.3)

    def test_embedding_client_allows_plain_http_only_on_numeric_loopback(self):
        client = EmbeddingHTTPClient(
            'http://127.0.0.1:18080/v1/embeddings',
            'x' * 40,
            opener=FakeOpener([FakeResponse({'recipe': RECIPE, 'vectors': [vector()]})]),
        )
        result = client.execute({'recipe': RECIPE, 'kind': 'query', 'texts': ['a']})
        self.assertEqual(len(result['vectors']), 1)
        with self.assertRaisesRegex(ValueError, 'EMBEDDING_URL'):
            EmbeddingHTTPClient('http://localhost:18080/v1/embeddings', 'x' * 40)

    def test_embedding_endpoint_token_and_traceparent_are_bounded(self):
        with self.assertRaisesRegex(ValueError, 'EMBEDDING_URL'):
            EmbeddingHTTPClient('http://embed.example/v1/embeddings', 'x' * 40)
        with self.assertRaisesRegex(ValueError, 'EMBEDDING_URL'):
            EmbeddingHTTPClient('https://embed.example/other', 'x' * 40)
        with self.assertRaisesRegex(ValueError, 'EMBEDDING_TOKEN'):
            EmbeddingHTTPClient('https://embed.example/v1/embeddings', 'short')

        client = EmbeddingHTTPClient(
            'https://embed.example/v1/embeddings',
            'x' * 40,
            opener=FakeOpener([]),
        )
        with self.assertRaisesRegex(ValueError, 'TRACEPARENT_INVALID'):
            client.execute(
                {'recipe': RECIPE, 'kind': 'query', 'texts': ['a']},
                traceparent='bad\r\nheader',
            )


if __name__ == '__main__':
    unittest.main()
