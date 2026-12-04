"""Tiny synthetic live Qdrant plus main-thread Python HTTP and JS MCP."""

import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
from wsgiref.simple_server import make_server

import numpy as np
from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.corpus_store import ingest_artifact
from session_search.local_user2 import User2Encoder
from session_search.maxsim_http import make_application
from session_search.maxsim_index import MaxSimIndex
from session_search.maxsim_operator import refresh
from session_search.semantic_transport import QdrantHTTPTransport
from test_corpus_store import _message, _write_capture

donor = runpy.run_path("experiments/044-semantic-search-live/probe.py")
api, inventory, require = (donor[k] for k in ("api", "inventory", "require"))
Quiet = runpy.run_path("experiments/075-maxsim-mcp-loopback/probe.py")["Quiet"]
COLLECTION = "/collections/theseus-ss500-mcp-076"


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
    texts = [
        "Проверка сохранения исходного сообщения.",
        " ".join(
            ["The team reviewed the report."] * 100
            + ["Preserve the archive."]
            + ["The meeting was scheduled."] * 100
        ),
        "A separate note about the database.",
    ]
    query = "Which instruction says to preserve the archive?"
    created = False
    try:
        require(
            api(
                COLLECTION,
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
        created = True
        require(
            api(
                COLLECTION + "/index?wait=true",
                {"field_name": "generations", "field_schema": "keyword"},
                "PUT",
            )["status"]
            == "completed",
            "INDEX",
        )
        with tempfile.TemporaryDirectory(prefix="ss500-synthetic-076-") as directory:
            root = Path(directory)
            corpus, receipts = root / "corpus", root / "receipts"
            messages = texts + [texts[0]]
            ingest_artifact(
                _write_capture(
                    root / "synthetic.zip",
                    "synthetic",
                    [_message(str(i), t, float(i + 1)) for i, t in enumerate(messages)],
                ),
                corpus,
            )
            encoder = User2Encoder(model)
            index = MaxSimIndex(
                QdrantHTTPTransport(donor["BASE"] + COLLECTION),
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
            q = np.asarray(encoder.encode([query], query=True)[0], dtype=np.float64)
            expected = {}
            for text in texts:
                windows = encoder.encode_windows([text])["documents"][0]
                scores = (
                    np.asarray([w["vector"] for w in windows], dtype=np.float64) @ q
                )
                best = int(np.argmax(scores))
                expected[text] = (
                    float(scores[best]),
                    windows[best]["start"],
                    windows[best]["end"],
                )
            require(
                [g["text"] for g in groups]
                == sorted(expected, key=lambda t: -expected[t][0]),
                "RANK",
            )
            errors = []
            for g in groups:
                score, start, end = expected[g["text"]]
                errors.append(abs(score - g["representative"]["score"]))
                require(g["winning_window"] == {"start": start, "end": end}, "INTERVAL")
            require(max(errors) <= 1e-5, "SCORE")
            require(result["feedback_readback"] and result["exact_replay"], "FEEDBACK")
            require(
                api(COLLECTION + "/points/count", {"exact": True}, "POST")["count"]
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
        if created:
            require(api(COLLECTION, method="DELETE") is True, "DELETE")
        require(inventory() == before, "INVENTORY_RESTORE")
    receipt["collection_inventory_restored"] = True
    return receipt


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
