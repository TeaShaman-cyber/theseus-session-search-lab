"""Compare bounded batch and independent query calls on live synthetic USER2/Qdrant."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from unittest.mock import patch

from opentelemetry import metrics, trace
from session_search.corpus_store import ingest_artifact
from session_search.embedding_service import EmbeddingService
from session_search.local_user2 import User2Encoder
from session_search.qdrant_index import QdrantIndex
from session_search import semantic_operator as operator
from session_search.semantic_transport import QdrantHTTPTransport
from test_corpus_store import _message, _write_capture

# Reuse the existing synthetic-only lab transport and inventory guard.
prior = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                           "044-semantic-search-live/probe.py"))
api, inventory, require, timed = (prior[k] for k in ("api", "inventory", "require", "timed"))
BASE = prior["BASE"]
NAME = "theseus-ss449-batch-046"
COLLECTION = "/collections/" + NAME
QUERIES = ["PostgreSQL transactions", "exact vector search", "Как сохранить результаты тестов?"]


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
        with tempfile.TemporaryDirectory(prefix="ss449-synthetic-") as directory:
            root = Path(directory)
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
            index = QdrantIndex(QdrantHTTPTransport(BASE + COLLECTION), tracer, meter)
            refresh = operator.operator_refresh(corpus, receipts, index, service.execute)
            require((refresh["status"], refresh["occurrences"], refresh["distinct"]) == ("READY", 5, 4),
                    "READY")
            def singles():
                return [operator.operator_search(corpus, receipts, index, service.execute, q, limit=4)
                        for q in QUERIES]

            def batch():
                return operator.operator_search_batch(corpus, receipts, index, service.execute,
                                                      QUERIES, limit=4)["results"]

            expected = singles()
            rows = []
            for mode in ("single", "batch", "batch", "single"):
                with (
                    patch.object(operator, "capture_generation", wraps=operator.capture_generation) as pre,
                    patch.object(operator, "locked_generation", wraps=operator.locked_generation) as post,
                    patch.object(index, "members", wraps=index.members) as members,
                ):
                    result, ms = timed(singles if mode == "single" else batch)
                require(result == expected, "RESULT_PARITY")
                cycles = len(QUERIES) if mode == "single" else 1
                require(pre.call_count == post.call_count == members.call_count == cycles, "VERIFICATION_COUNT")
                rows.append({"mode": mode, "wall_ms": ms, "source_captures": pre.call_count + post.call_count,
                             "membership_checks": members.call_count})
            env = {k: os.environ[k] for k in ("PATH", "HOME", "PYTHONPATH", "LANG",
                    "SSL_CERT_FILE", "SSL_CERT_DIR") if k in os.environ}
            env.update(SESSION_SEARCH_CORPUS=str(corpus),
                       SESSION_SEARCH_SEMANTIC_RECEIPT_DIR=str(receipts),
                       SESSION_SEARCH_QDRANT_COLLECTION_URL=BASE + COLLECTION,
                       SESSION_SEARCH_EMBEDDING_MODE="local",
                       SESSION_SEARCH_LOCAL_MODEL=str(model))
            process, cold_ms = timed(lambda: subprocess.run(
                [sys.executable, "-m", "session_search.semantic_operator", "search-batch", "--limit", "4"],
                input=json.dumps(QUERIES), text=True, capture_output=True, env=env, timeout=90, check=False))
            require(process.returncode == 0, "CLI_FAILED")
            require(json.loads(process.stdout) == {"query_count": 3, "results": expected}, "CLI_PARITY")
            result = {"scope": "synthetic-only", "queries": 3, "distinct": 4,
                      "occurrences": 5, "comparisons": rows,
                      "exact_result_parity": True, "cold_batch_cli_ms": cold_ms,
                      "cold_batch_cli_parity": True}
    finally:
        if created:
            require(api(COLLECTION, method="DELETE") is True, "DELETE_TEMP_COLLECTION")
            require(inventory() == before, "INVENTORY_RESTORE")
    result["collection_inventory_restored"] = True
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True))
