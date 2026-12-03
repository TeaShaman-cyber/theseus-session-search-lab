"""Opt-in live synthetic search smoke on the existing Qdrant lab.

Run from repository root with the pinned USER2 environment and OTel API:
PYTHONPATH=.:tests python experiments/044-semantic-search-live/probe.py MODEL_DIR
Never supply real conversation data. The receipt is aggregate-only.
"""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, Request, HTTPRedirectHandler

from opentelemetry import metrics, trace
from session_search.corpus_store import ingest_artifact
from session_search.embedding_service import EmbeddingService
from session_search.local_semantic import RECIPE
from session_search.local_user2 import User2Encoder
from session_search.qdrant_index import QdrantIndex
from session_search.semantic_generation import capture_generation
from session_search.semantic_operator import operator_refresh, operator_search
from session_search.semantic_transport import QdrantHTTPTransport
from test_corpus_store import _message, _write_capture

BASE = "https://qdrant.int.exe.xyz"
NAME = "theseus-ss446-search-044"
COLLECTION = "/collections/" + NAME


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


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


def timed(call):
    started = time.monotonic()
    value = call()
    return value, round((time.monotonic() - started) * 1000, 3)


def build_fixture(root, collection, model):
    """Shared four-text synthetic fixture, including one duplicate occurrence."""
    corpus, receipts = root / "corpus", root / "receipts"
    texts = [
        "PostgreSQL transactions commit atomically.",
        "Проверка точного поиска в Qdrant.",
        "Tea leaves are dried after rolling.",
        "Результаты тестирования сохранены в отчёте.",
    ]
    ingest_artifact(_write_capture(root / "a.zip", "synthetic-a",
        [_message("a" + str(i), text, float(i + 1), role="user")
         for i, text in enumerate(texts)], title="Synthetic A"), corpus)
    ingest_artifact(_write_capture(root / "b.zip", "synthetic-b",
        [_message("b0", texts[0], 5.0, role="user")], title="Synthetic B"), corpus)
    tracer, meter = trace.get_tracer("synthetic"), metrics.get_meter("synthetic")
    service = EmbeddingService(lambda: User2Encoder(model), tracer, meter)
    index = QdrantIndex(QdrantHTTPTransport(BASE + collection), tracer, meter)
    return corpus, receipts, texts, service, index


def run(model):
    before = inventory()
    require(NAME not in before, "COLLECTION_EXISTS")
    created = False
    try:
        require(api(COLLECTION, {"vectors": {"size": 384, "distance": "Dot"}}, "PUT") is True,
                "CREATE")
        created = True
        require(api(COLLECTION + "/index?wait=true",
                    {"field_name": "generations", "field_schema": "keyword"}, "PUT")["status"]
                == "completed", "INDEX")
        with tempfile.TemporaryDirectory(prefix="ss446-synthetic-") as directory:
            corpus, receipts, texts, service, index = build_fixture(
                Path(directory), COLLECTION, model)
            refresh, refresh_ms = timed(lambda: operator_refresh(corpus, receipts, index, service.execute))
            require((refresh["status"], refresh["occurrences"], refresh["distinct"]) == ("READY", 5, 4),
                    "READY")
            plan, capture_ms = timed(lambda: capture_generation(corpus))
            members, membership_ms = timed(lambda: index.members(plan.generation))
            require(members == list(plan.keys), "MEMBERSHIP")
            docs = service.execute({"recipe": RECIPE, "kind": "document", "texts": list(plan.texts)})["vectors"]
            errors, search_ms = [], []
            for query in [texts[0], "exact vector search", "Как сохранить результаты тестов?"]:
                q = service.execute({"recipe": RECIPE, "kind": "query", "texts": [query]})["vectors"][0]
                scores = {text: math.fsum(a * b for a, b in zip(q, vector, strict=True))
                          for text, vector in zip(plan.texts, docs, strict=True)}
                expected = sorted(scores, key=lambda text: -scores[text])
                result, elapsed = timed(lambda query=query: operator_search(
                    corpus, receipts, index, service.execute, query, limit=4, max_bytes=65536))
                search_ms.append(elapsed)
                require(result["status"] == "FOUND" and not result["output_truncated"], "SEARCH")
                require([g["text"] for g in result["groups"]] == expected, "EXACT_RANK")
                for group in result["groups"]:
                    errors.append(abs(group["representative"]["score"] - scores[group["text"]]))
                    ids = [o["message_id"] for o in group["occurrences"]]
                    expected_ids = ["a0", "b0"] if group["text"] == texts[0] else ["a" + str(texts.index(group["text"]))]
                    require(ids == expected_ids, "SOURCE_READBACK")
                require(result["currentness"] == "UNKNOWN_WITHOUT_SOURCE_WATERMARK", "CURRENTNESS")
            require(max(errors) <= 1e-5, "SCORE_PARITY")
            env = {k: os.environ[k] for k in ("PATH", "HOME", "PYTHONPATH", "LANG",
                    "SSL_CERT_FILE", "SSL_CERT_DIR") if k in os.environ}
            env.update(SESSION_SEARCH_CORPUS=str(corpus),
                       SESSION_SEARCH_SEMANTIC_RECEIPT_DIR=str(receipts),
                       SESSION_SEARCH_QDRANT_COLLECTION_URL=BASE + COLLECTION,
                       SESSION_SEARCH_EMBEDDING_MODE="local",
                       SESSION_SEARCH_LOCAL_MODEL=str(model))
            process, cli_ms = timed(lambda: subprocess.run(
                [sys.executable, "-m", "session_search.semantic_operator", "search", "--max-bytes", "2"],
                input=texts[0], text=True, capture_output=True, env=env, timeout=90, check=False))
            require(process.returncode == 0, "CLI_FAILED")
            bounded = json.loads(process.stdout)
            require(bounded["status"] == "TRUNCATED" and bounded["candidate_count"] == 4
                    and bounded["groups"] == [] and bounded["output_truncated"], "CLI_BOUND")
            result = {"scope": "synthetic-only", "distinct": 4, "occurrences": 5,
                      "rank_checks": 3, "occurrence_readbacks": 15, "max_score_error": max(errors),
                      "refresh_ms": refresh_ms, "capture_probe_ms": capture_ms,
                      "membership_probe_ms": membership_ms, "search_ms": search_ms,
                      "cold_cli_truncation_ms": cli_ms, "cli_truncation_pass": True}
    finally:
        if created:
            require(api(COLLECTION, method="DELETE") is True, "DELETE_TEMP_COLLECTION")
            require(inventory() == before, "INVENTORY_RESTORE")
    result["collection_inventory_restored"] = True
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True))
