"""Qualify the remote embedding seam with real USER2 and existing cloud Qdrant."""

import json
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import threading
import uuid
from wsgiref.simple_server import make_server

from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.embedding_http import EmbeddingApplication
from session_search.embedding_service import EmbeddingService
from session_search.local_user2 import FILES, User2Encoder
from session_search.maxsim_index import MaxSimIndex
from session_search.maxsim_operator import refresh, search
from session_search.remote_user2 import RemoteUser2Encoder, load_tokenizer
from session_search.semantic_transport import EmbeddingHTTPClient, QdrantHTTPTransport

donor = runpy.run_path("experiments/044-semantic-search-live/probe.py")
api, inventory, require = (donor[k] for k in ("api", "inventory", "require"))
shared = runpy.run_path("experiments/075-maxsim-mcp-loopback/probe.py")
Quiet, prepare_fixture, audit_rank, QUERY = (
    shared[k] for k in ("Quiet", "prepare_fixture", "audit_rank", "QUERY")
)
cleanup = runpy.run_path("experiments/076-maxsim-mcp-live/lifecycle.py")[
    "cleanup_collection"
]


def run(model):
    before = inventory()
    require(before == [], "LAB_NOT_EMPTY")
    name = "theseus-ss500-embedding-077-" + uuid.uuid4().hex
    collection = "/collections/" + name
    attempted = False
    tracer = NoOpTracerProvider().get_tracer("test")
    meter = NoOpMeterProvider().get_meter("test")
    try:
        attempted = True
        require(
            api(
                collection,
                {
                    "vectors": {
                        "size": 384,
                        "distance": "Dot",
                        "multivector_config": {"comparator": "max_sim"},
                    },
                    "hnsw_config": {"m": 0},
                },
                "PUT",
            )
            is True,
            "CREATE",
        )
        require(
            api(
                collection + "/index?wait=true",
                {"field_name": "generations", "field_schema": "keyword"},
                "PUT",
            )["status"]
            == "completed",
            "INDEX",
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            corpus, receipts, texts = prepare_fixture(root)
            tokenizer_dir = root / "tokenizer"
            tokenizer_dir.mkdir()
            for filename in FILES:
                shutil.copyfile(model / filename, tokenizer_dir / filename)
            service = EmbeddingService(lambda: User2Encoder(model), tracer, meter)
            token = "synthetic-test-token-not-for-production"
            with make_server(
                "127.0.0.1",
                0,
                EmbeddingApplication(service.execute, token),
                handler_class=Quiet,
            ) as server:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    encoder = RemoteUser2Encoder(
                        EmbeddingHTTPClient(
                            f"http://127.0.0.1:{server.server_port}/v1/embeddings",
                            token,
                        ),
                        load_tokenizer(tokenizer_dir),
                    )
                    index = MaxSimIndex(
                        QdrantHTTPTransport(donor["BASE"] + collection), tracer, meter
                    )
                    first = refresh(corpus, receipts, index, encoder)
                    require(
                        first["status"] == "READY" and first["encoded"] == 3, "READY"
                    )
                    result = search(
                        corpus,
                        receipts,
                        index,
                        encoder,
                        QUERY,
                        limit=3,
                        max_bytes=65536,
                    )
                    groups = result["groups"]
                    require(
                        len(groups) == 3
                        and sum(g["occurrence_count"] for g in groups) == 4,
                        "ROSTER",
                    )
                    errors = audit_rank(service.encoder, texts, groups)
                    replay = refresh(corpus, receipts, index, encoder)
                    require(replay["encoded"] == 0 and replay["reused"] == 3, "REPLAY")
                    require(
                        api(collection + "/points/count", {"exact": True}, "POST")[
                            "count"
                        ]
                        == 3,
                        "COUNT",
                    )
                finally:
                    server.shutdown()
                    thread.join()
            receipt = {
                "status": "PASS",
                "documents": 3,
                "occurrences": 4,
                "remote_embedding_http": True,
                "tokenizer_only_client": True,
                "actual_cloud_qdrant": True,
                "encoded_on_replay": 0,
                "rank_and_window_parity": True,
                "maximum_score_error": max(errors),
                "azure_execution": False,
                "private_data_transfer": False,
            }
    finally:
        cleanup(api, inventory, before, name, attempted=attempted)
    receipt["collection_inventory_restored"] = True
    return receipt


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
