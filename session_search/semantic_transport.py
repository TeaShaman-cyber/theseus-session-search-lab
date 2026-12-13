"""Bounded HTTP transports for qualified semantic generation operations."""
from __future__ import annotations

import json
import re
import struct
import time
import signal
import threading
import zlib
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .embedding_service import MAX_BYTES, checked_embedding_request, checked_window_response
from .user2_windows import WINDOW_RECIPE
from .local_semantic import RECIPE, vector_blob
from .strict_json import StrictJsonError, loads_strict


MAX_QDRANT_BODY = 4_000_000
MAX_EMBEDDING_BODY = 6 * MAX_BYTES + 4096
MAX_HTTP_RESPONSE = 4_000_000
TRACEPARENT = re.compile(r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}")
COLLECTION_PATH = re.compile(r"/collections/[A-Za-z0-9][A-Za-z0-9._-]{0,254}")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _set_response_timeout(response, timeout):
    fp = getattr(response, "fp", None)
    raw = getattr(fp, "raw", None)
    sock = getattr(raw, "_sock", None)
    if sock is not None and callable(getattr(sock, "settimeout", None)):
        sock.settimeout(max(0.001, timeout))
        return True
    return False


def _read_json(response, code, timeout, *, allow_gzip=False):
    deadline = time.monotonic() + timeout
    read1 = getattr(response, "read1", None)
    if callable(read1):
        chunks = []
        total = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(code + "_DEADLINE")
            _set_response_timeout(response, remaining)
            chunk = read1(min(65536, MAX_HTTP_RESPONSE + 1 - total))
            if not chunk:
                break
            if not isinstance(chunk, (bytes, bytearray)):
                raise RuntimeError(code + "_RESPONSE")
            chunks.append(bytes(chunk))
            total += len(chunk)
            if total > MAX_HTTP_RESPONSE:
                raise RuntimeError(code + "_RESPONSE_LIMIT")
        raw = b"".join(chunks)
    else:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(code + "_DEADLINE")
        _set_response_timeout(response, remaining)
        raw = response.read(MAX_HTTP_RESPONSE + 1)
        if not isinstance(raw, (bytes, bytearray)):
            raise RuntimeError(code + "_RESPONSE")
        raw = bytes(raw)
        if time.monotonic() > deadline:
            raise TimeoutError(code + "_DEADLINE")
        if len(raw) > MAX_HTTP_RESPONSE:
            raise RuntimeError(code + "_RESPONSE_LIMIT")
    encoding = getattr(response, "headers", {}).get("Content-Encoding", "identity").strip().lower()
    if encoding == "gzip" and allow_gzip:
        # Keep the existing limit on both wire bytes and decoded bytes.
        # A single complete gzip member is the negotiated Qdrant response.
        try:
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            raw = decoder.decompress(raw, MAX_HTTP_RESPONSE + 1)
        except zlib.error:
            raise RuntimeError(code + "_RESPONSE_ENCODING") from None
        if len(raw) > MAX_HTTP_RESPONSE:
            raise RuntimeError(code + "_RESPONSE_LIMIT")
        if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise RuntimeError(code + "_RESPONSE_ENCODING")
    elif encoding != "identity":
        raise RuntimeError(code + "_RESPONSE_ENCODING")
    try:
        text = raw.decode("utf-8")
        return loads_strict(text)
    except (UnicodeDecodeError, StrictJsonError):
        raise RuntimeError(code + "_RESPONSE") from None


def _request_json(opener, request, timeout, code):
    if (
        not hasattr(signal, "setitimer")
        or threading.current_thread() is not threading.main_thread()
    ):
        raise RuntimeError(code + "_DEADLINE_UNAVAILABLE")
    previous_handler = signal.getsignal(signal.SIGALRM)
    previous_timer = signal.getitimer(signal.ITIMER_REAL)
    started = time.monotonic()
    deadline = started + timeout

    def expired(signum, frame):
        raise TimeoutError(code + "_DEADLINE")

    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, timeout)
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(code + "_DEADLINE")
        with opener.open(request, timeout=remaining) as response:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(code + "_DEADLINE")
            return _read_json(
                response, code, remaining,
                allow_gzip=request.get_header("Accept-encoding") == "gzip",
            )
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if previous_timer[0] > 0:
            elapsed = time.monotonic() - started
            remaining = max(0.001, previous_timer[0] - elapsed)
            signal.setitimer(signal.ITIMER_REAL, remaining, previous_timer[1])


def _endpoint(value, expected_path, code, *, allow_loopback_http=False):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError(code)
    parts = urlsplit(value)
    secure = parts.scheme == "https"
    loopback = (
        allow_loopback_http
        and parts.scheme == "http"
        and parts.hostname in ("127.0.0.1", "::1")
    )
    if (
        not (secure or loopback)
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or parts.path != expected_path
    ):
        raise ValueError(code)
    return value


def _relative_qdrant_path(value):
    if not isinstance(value, str) or len(value) > 1024:
        raise ValueError("QDRANT_PATH")
    if value == "":
        return value
    parts = urlsplit(value)
    if (
        not value.startswith("/")
        or value.startswith("//")
        or parts.scheme
        or parts.netloc
        or parts.fragment
        or any(part == ".." for part in parts.path.split("/"))
        or any(ord(char) < 32 for char in value)
    ):
        raise ValueError("QDRANT_PATH")
    return value


def _wire_json(value, code, limit):
    try:
        raw = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise ValueError(code) from None
    if len(raw) > limit:
        raise ValueError(code + "_LIMIT")
    return raw


class QdrantHTTPTransport:
    """One pre-existing collection; no collection lifecycle or redirect authority."""

    def __init__(self, collection_url, *, api_key=None, opener=None, timeout=30):
        if not isinstance(collection_url, str):
            raise ValueError("QDRANT_URL")
        normalized = collection_url[:-1] if collection_url.endswith("/") else collection_url
        parts = urlsplit(normalized)
        if not COLLECTION_PATH.fullmatch(parts.path):
            raise ValueError("QDRANT_URL")
        self.base = _endpoint(normalized, parts.path, "QDRANT_URL")
        if api_key is not None:
            if not isinstance(api_key, str) or not re.fullmatch(r"[!-~]{1,512}", api_key):
                raise ValueError("QDRANT_API_KEY")
        if type(timeout) not in (int, float) or not 1 <= timeout <= 120:
            raise ValueError("HTTP_TIMEOUT")
        self._api_key = api_key
        self._opener = opener or build_opener(_NoRedirect())
        self._timeout = timeout

    def __call__(self, method, path, body):
        if method not in ("GET", "POST", "PUT", "DELETE"):
            raise ValueError("QDRANT_METHOD")
        path = _relative_qdrant_path(path)
        if method in ("GET", "DELETE") and body is not None:
            raise ValueError("QDRANT_BODY")
        if method in ("POST", "PUT") and not isinstance(body, dict):
            raise ValueError("QDRANT_BODY")
        raw = None if body is None else _wire_json(body, "QDRANT_BODY", MAX_QDRANT_BODY)
        headers = {"Accept-Encoding": "gzip"}
        if raw is not None:
            headers["Content-Type"] = "application/json"
        if self._api_key is not None:
            headers["api-key"] = self._api_key
        request = Request(self.base + path, data=raw, method=method, headers=headers)
        try:
            payload = _request_json(
                self._opener,
                request,
                self._timeout,
                "QDRANT_HTTP",
            )
        except HTTPError as exc:
            raise RuntimeError(f"QDRANT_HTTP_{exc.code}") from None
        except (URLError, OSError, TimeoutError):
            raise RuntimeError("QDRANT_HTTP_TRANSPORT") from None
        if not isinstance(payload, dict) or payload.get("status") != "ok" or "result" not in payload:
            raise RuntimeError("QDRANT_HTTP_RESPONSE")
        return payload["result"]


def _traceparent(value):
    if value is None:
        return None
    if not isinstance(value, str) or not TRACEPARENT.fullmatch(value):
        raise ValueError("TRACEPARENT_INVALID")
    trace_id = value[3:35]
    span_id = value[36:52]
    if trace_id == "0" * 32 or span_id == "0" * 16:
        raise ValueError("TRACEPARENT_INVALID")
    return value


def _canonical_response(payload, expected_count):
    if not isinstance(payload, dict) or set(payload) != {"recipe", "vectors"}:
        raise ValueError("ENCODER_RESPONSE")
    if payload["recipe"] != RECIPE:
        raise ValueError("RECIPE_MISMATCH")
    vectors = payload["vectors"]
    if not isinstance(vectors, list) or len(vectors) != expected_count:
        raise ValueError("VECTOR_ROSTER")
    canonical = []
    for vector in vectors:
        raw = vector_blob(vector)
        canonical.append(list(struct.unpack("<384f", raw)))
    return {"recipe": RECIPE, "vectors": canonical}


class EmbeddingHTTPClient:
    """Fixed embedding route; bearer credential is deployment/operator configuration."""

    def __init__(self, endpoint, token, *, opener=None, timeout=30):
        self.endpoint = _endpoint(
            endpoint,
            "/v1/embeddings",
            "EMBEDDING_URL",
            allow_loopback_http=True,
        )
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{32,256}", token):
            raise ValueError("EMBEDDING_TOKEN")
        if type(timeout) not in (int, float) or not 1 <= timeout <= 120:
            raise ValueError("HTTP_TIMEOUT")
        self._token = token
        if opener is None:
            parts = urlsplit(self.endpoint)
            if parts.scheme == "http" and parts.hostname in ("127.0.0.1", "::1"):
                opener = build_opener(ProxyHandler({}), _NoRedirect())
            else:
                opener = build_opener(_NoRedirect())
        self._opener = opener
        self._timeout = timeout

    def execute(self, payload, *, traceparent=None):
        _, texts = checked_embedding_request(payload)
        traceparent = _traceparent(traceparent)
        raw = _wire_json(payload, "EMBEDDING_BODY", MAX_EMBEDDING_BODY)
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + self._token,
        }
        if traceparent is not None:
            headers["traceparent"] = traceparent
        request = Request(self.endpoint, data=raw, method="POST", headers=headers)
        try:
            result = _request_json(
                self._opener,
                request,
                self._timeout,
                "EMBEDDING_HTTP",
            )
        except HTTPError as exc:
            raise RuntimeError(f"EMBEDDING_HTTP_{exc.code}") from None
        except (URLError, OSError, TimeoutError):
            raise RuntimeError("EMBEDDING_HTTP_TRANSPORT") from None
        if payload["recipe"] == WINDOW_RECIPE:
            return checked_window_response(result)
        return _canonical_response(result, len(texts))
