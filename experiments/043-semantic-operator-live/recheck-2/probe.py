"""Synthetic operator CLI smoke; no private data or permanent collection."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import build_opener, Request, HTTPRedirectHandler
from wsgiref.simple_server import make_server, WSGIRequestHandler
import zipfile

from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider
from session_search.corpus_store import ingest_artifact
from session_search.embedding_http import EmbeddingApplication
from session_search.embedding_service import EmbeddingService
from session_search.local_semantic import RECIPE
from session_search.local_user2 import User2Encoder
from session_search.semantic_transport import EmbeddingHTTPClient

BASE = "https://qdrant.int.exe.xyz"
COLLECTION = "theseus-ss427-operator-043c"
P = "/collections/" + COLLECTION
SOURCE = "1b0779197abf040d49da84504de12282a7a168d7"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def require(ok, code):
    if not ok:
        raise RuntimeError(code)


def api(path, body=None, method=None):
    raw = None if body is None else json.dumps(body).encode()
    with build_opener(NoRedirect()).open(
        Request(BASE + path, data=raw, method=method,
                headers={"Content-Type": "application/json"}), timeout=30
    ) as response:
        payload = json.loads(response.read(4_000_001))
    require(payload.get("status") == "ok", "QDRANT_STATUS")
    return payload["result"]


def inventory():
    return sorted(item["name"] for item in api("/collections")["collections"])


def capture(path, sid, texts):
    data = json.dumps({
        "conversation_id": sid, "title": "Synthetic smoke",
        "page_info": {"has_previous_page": False, "has_next_page": False},
        "messages": [
            {"id": sid + str(i), "author": {"role": "user"}, "create_time": float(i+1),
             "content": {"content_type": "text", "parts": [text]}}
            for i, text in enumerate(texts)
        ],
    }, sort_keys=True).encode()
    member = "optional/conversation-1.bin"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({
            "schema": "barn-doctor-export:v1", "files": [
                {"name": member, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            ]
        }))
        archive.writestr(member, data)
    return path


def cli(env, *args):
    started = time.monotonic()
    p = subprocess.run([sys.executable, "-m", "session_search.semantic_operator", *args],
                       env=env, capture_output=True, timeout=180, check=False)
    require(p.returncode == 0, "CLI_FAILED_" + args[0].upper())
    output = json.loads(p.stdout)
    require(output["currentness"] == "UNKNOWN_WITHOUT_SOURCE_WATERMARK", "CURRENTNESS")
    return output, round(time.monotonic() - started, 3)


def counts(output, expected):
    require(tuple(output[k] for k in ("occurrences", "distinct", "encoded", "reused")) == expected,
            "COUNTS")
    require(output["status"] == "READY", "READY")


def run(model):
    before = inventory()
    require(COLLECTION not in before, "COLLECTION_EXISTS")
    created = False
    result = {}
    try:
        require(api(P, {"vectors": {"size": 384, "distance": "Dot"}}, "PUT") is True, "CREATE")
        created = True
        require(api(P + "/index?wait=true",
                    {"field_name": "generations", "field_schema": "keyword"}, "PUT")["status"]
                == "completed", "INDEX")
        with tempfile.TemporaryDirectory(prefix="ss427-synthetic-") as directory:
            root = Path(directory)
            corpus, receipts = root / "corpus", root / "receipts"
            texts = [f"Synthetic operator document number {i:03}." for i in range(9)]
            ingest_artifact(capture(root / "first.zip", "synthetic-a", texts), corpus)
            env = {k: os.environ[k] for k in ("PATH", "HOME", "PYTHONPATH", "LANG",
                    "SSL_CERT_FILE", "SSL_CERT_DIR") if k in os.environ}
            env.update(SESSION_SEARCH_CORPUS=str(corpus),
                       SESSION_SEARCH_SEMANTIC_RECEIPT_DIR=str(receipts),
                       SESSION_SEARCH_QDRANT_COLLECTION_URL=BASE + P,
                       SESSION_SEARCH_EMBEDDING_MODE="local",
                       SESSION_SEARCH_LOCAL_MODEL=str(model))
            capture_out, _ = cli(env, "capture")
            require((capture_out["occurrences"], capture_out["distinct"]) == (9, 9), "CAPTURE")
            unready, _ = cli(env, "status")
            require(unready["status"] == "UNREADY", "INITIAL_STATUS")
            first, first_s = cli(env, "refresh", "--batch-size", "8")
            counts(first, (9, 9, 9, 0))
            require(first["receipt_created"], "FIRST_RECEIPT")
            ready, _ = cli(env, "status")
            require(ready["status"] == "READY", "FIRST_STATUS")
            ingest_artifact(capture(root / "next.zip", "synthetic-b",
                                   [texts[0], "Synthetic new alpha.", "Synthetic new beta."]), corpus)
            unready, _ = cli(env, "status")
            require(unready["status"] == "UNREADY", "CHANGED_STATUS")
            service = EmbeddingService(lambda: User2Encoder(model),
                NoOpTracerProvider().get_tracer("synthetic"), NoOpMeterProvider().get_meter("synthetic"))
            calls = []
            def execute(payload, *, traceparent=None):
                calls.append(len(payload["texts"]))
                return service.execute(payload, traceparent=traceparent)

            token = secrets.token_hex(32)
            with make_server("127.0.0.1", 0, EmbeddingApplication(execute, token),
                             handler_class=Quiet) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    url = f"http://127.0.0.1:{server.server_port}/v1/embeddings"
                    fixture = {"recipe": RECIPE, "kind": "query", "texts": ["Synthetic fixture query."]}
                    require(EmbeddingHTTPClient(url, token).execute(fixture) ==
                            service.execute(fixture), "FP32_HTTP_EQUIVALENCE")
                    calls.clear()
                    env.pop("SESSION_SEARCH_LOCAL_MODEL")
                    env.update(SESSION_SEARCH_EMBEDDING_MODE="http",
                               SESSION_SEARCH_EMBEDDING_URL=url, SESSION_SEARCH_EMBEDDING_TOKEN=token)
                    second, second_s = cli(env, "refresh", "--batch-size", "3")
                    counts(second, (12, 11, 2, 9))
                    require(second["receipt_created"] and sum(calls) == 2, "REFRESH_MISSES")
                    files = {f.name: (f.read_bytes(), f.stat().st_mtime_ns)
                             for f in receipts.glob("ready-*.json")}
                    require(len(files) == 2, "RECEIPTS")
                    require(all(f.stat().st_mode & 0o777 == 0o600 for f in receipts.glob("ready-*.json")),
                            "RECEIPT_MODE")
                    calls.clear()
                    replay, replay_s = cli(env, "refresh", "--batch-size", "1")
                    counts(replay, (12, 11, 0, 11))
                    require(not replay["receipt_created"] and calls == [], "REPLAY_WORK")
                    require(files == {f.name: (f.read_bytes(), f.stat().st_mtime_ns)
                                     for f in receipts.glob("ready-*.json")}, "REPLAY_NO_CLOBBER")
                    status, _ = cli(env, "status")
                    require(status["status"] == "READY", "FINAL_STATUS")
                    require(api(P + "/points/count", {"exact": True})["count"] == 11, "PHYSICAL_COUNT")
                    result = {"source_commit": SOURCE, "scope": "synthetic-only",
                              "first": first, "first_s": first_s, "refresh": second,
                              "refresh_s": second_s, "replay": replay, "replay_s": replay_s,
                              "http_local_fp32_equivalence": True, "replay_http_calls": 0,
                              "physical_vectors": 11, "private_no_clobber_receipts": 2}
                finally:
                    server.shutdown()
                    thread.join(5)
    finally:
        if created:
            require(api(P, method="DELETE") is True, "DELETE_TEMP_COLLECTION")
            require(inventory() == before, "INVENTORY_RESTORE")
    result["collection_inventory_restored"] = True
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True))
