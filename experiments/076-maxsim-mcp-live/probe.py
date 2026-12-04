"""Tiny synthetic live Qdrant plus main-thread Python HTTP and JS MCP."""

import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import uuid
from wsgiref.simple_server import make_server

from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.local_user2 import User2Encoder
from session_search.maxsim_http import make_application
from session_search.maxsim_index import MaxSimIndex
from session_search.maxsim_operator import refresh
from session_search.semantic_transport import QdrantHTTPTransport

donor = runpy.run_path("experiments/044-semantic-search-live/probe.py")
api, inventory, require = (donor[k] for k in ("api", "inventory", "require"))
shared = runpy.run_path("experiments/075-maxsim-mcp-loopback/probe.py")
Quiet, prepare_fixture, audit_rank = (
    shared[k] for k in ("Quiet", "prepare_fixture", "audit_rank")
)
cleanup_collection = runpy.run_path(str(Path(__file__).with_name("lifecycle.py")))[
    "cleanup_collection"
]


def invoke(app, root):
    # Qdrant transport's strict deadline uses SIGALRM in the main thread.
    # Run the client separately, without threading the WSGI request handler.
    with make_server("127.0.0.1", 0, app, handler_class=Quiet) as server:
        server.timeout = 0.25
        with (
            (root / "client.json").open("w+") as output,
            tempfile.TemporaryFile() as err,
        ):
            with subprocess.Popen(
                [
                    str(Path.home() / ".local/bin/node"),
                    "experiments/075-maxsim-mcp-loopback/probe.mjs",
                    str(server.server_port),
                ],
                stdout=output,
                stderr=err,
            ) as child:
                deadline = time.monotonic() + 60
                try:
                    while child.poll() is None:
                        require(time.monotonic() < deadline, "CLIENT_TIMEOUT")
                        server.handle_request()
                    require(child.returncode == 0, "CLIENT_FAILED")
                    output.seek(0)
                    return json.load(output)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()


def run(model):
    before = inventory()
    require(before == [], "LAB_NOT_EMPTY")
    name = "theseus-ss500-mcp-076-" + uuid.uuid4().hex
    collection = "/collections/" + name
    attempted = False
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
        with tempfile.TemporaryDirectory(prefix="ss500-synthetic-076-") as directory:
            root = Path(directory)
            corpus, receipts, texts = prepare_fixture(root)
            encoder = User2Encoder(model)
            index = MaxSimIndex(
                QdrantHTTPTransport(donor["BASE"] + collection),
                NoOpTracerProvider().get_tracer("test"),
                NoOpMeterProvider().get_meter("test"),
            )
            first = refresh(corpus, receipts, index, encoder)
            require(first["status"] == "READY" and first["encoded"] == 3, "READY")
            app = make_application(
                corpus,
                receipts,
                index,
                encoder,
                "synthetic-test-token-not-for-production",
                max_bytes=65536,
            )
            started = time.monotonic()
            result = invoke(app, root)
            elapsed = time.monotonic() - started
            groups = result["search"]["groups"]
            require(
                len(groups) == 3 and sum(g["occurrence_count"] for g in groups) == 4,
                "ROSTER",
            )
            errors = audit_rank(encoder, texts, groups)
            require(result["feedback_readback"] and result["exact_replay"], "FEEDBACK")
            require(
                api(collection + "/points/count", {"exact": True}, "POST")["count"]
                == 3,
                "COUNT",
            )
            receipt = {
                "status": "PASS",
                "scope": "tiny synthetic real Qdrant and USER2 with main-thread loopback MCP",
                "documents": 3,
                "occurrences": 4,
                "requested_limit": 35,
                "configured_limit": 40,
                "rank_and_window_parity": True,
                "maximum_score_error": max(errors),
                "client_wall_seconds": round(elapsed, 3),
                "feedback_readback": True,
                "exact_replay": True,
                "live_feedback_write": False,
            }
    finally:
        cleanup_collection(api, inventory, before, name, attempted=attempted)
    receipt["collection_inventory_restored"] = True
    return receipt


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
