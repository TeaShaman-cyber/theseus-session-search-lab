"""Tiny synthetic live CLI qualification; no real corpus data."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time

import numpy as np

from session_search.corpus_store import ingest_artifact
from session_search.local_user2 import User2Encoder
from session_search.maxsim_manifest import generation_id
from session_search.semantic_generation import capture_generation
from test_corpus_store import _message, _write_capture

donor = runpy.run_path("experiments/044-semantic-search-live/probe.py")
api, inventory, require = (donor[k] for k in ("api", "inventory", "require"))
NAME = "theseus-ss500-cli-074"
COLLECTION = "/collections/" + NAME
BASE = donor["BASE"]


def invoke(env, args, query=""):
    start = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-m", "session_search.maxsim_cli", *args],
        input=query,
        text=True,
        capture_output=True,
        env=env,
        timeout=60,
        check=False,
    )
    if proc.returncode:
        # CLI diagnostics are sanitized by the operator.
        raise RuntimeError("CLI_FAILED:" + proc.stderr[-250:])
    return json.loads(proc.stdout), round(time.monotonic() - start, 3)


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
        with tempfile.TemporaryDirectory(prefix="ss500-synthetic-074-") as directory:
            root = Path(directory)
            corpus, receipts = root / "corpus", root / "receipts"

            def ingest(name, messages):
                ingest_artifact(
                    _write_capture(
                        root / (name + ".zip"),
                        name,
                        [
                            _message(str(i), t, float(i + 1))
                            for i, t in enumerate(messages)
                        ],
                    ),
                    corpus,
                )

            ingest("one", [texts[0], texts[1], texts[0]])
            env = dict(os.environ)
            env.pop("SESSION_SEARCH_MAXSIM_API_KEY", None)
            env.pop("SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION", None)
            env.update(
                SESSION_SEARCH_CORPUS=str(corpus),
                SESSION_SEARCH_LOCAL_MODEL=str(model),
                SESSION_SEARCH_MAXSIM_RECEIPT_DIR=str(receipts),
                SESSION_SEARCH_MAXSIM_COLLECTION_URL=BASE + COLLECTION,
            )
            prior = generation_id(capture_generation(corpus))
            first, t1 = invoke(env, ["refresh"])
            require(
                (first["status"], first["encoded"], first["reused"]) == ("READY", 2, 0),
                "FIRST",
            )
            # Deliberately omit the model for metadata-only status.
            status_env = {
                k: v for k, v in env.items() if k != "SESSION_SEARCH_LOCAL_MODEL"
            }
            status, t2 = invoke(status_env, ["status"])
            require(status["status"] == "READY" and status["distinct"] == 2, "STATUS")
            ingest("two", [texts[2]])
            env["SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION"] = prior
            delta, t3 = invoke(env, ["refresh"])
            require(
                (delta["encoded"], delta["reused"], delta["distinct"]) == (1, 2, 3),
                "DELTA",
            )
            result, t4 = invoke(
                env, ["search", "--limit", "3", "--max-bytes", "65536"], query
            )
            require(
                result["status"] == "FOUND" and result["feedback_required"], "SEARCH"
            )
            require(
                len(result["request_ref"]) == 32 and len(result["groups"]) == 3,
                "ROSTER",
            )
            require(
                sum(g["occurrence_count"] for g in result["groups"]) == 4, "OCCURRENCES"
            )
            encoder = User2Encoder(model)
            q = np.asarray(encoder.encode([query], query=True)[0], dtype=np.float64)
            expected = {}
            for text in texts:
                rows = encoder.encode_windows([text])["documents"][0]
                scores = np.asarray([w["vector"] for w in rows], dtype=np.float64) @ q
                best = int(np.argmax(scores))
                expected[text] = (
                    float(scores[best]),
                    rows[best]["start"],
                    rows[best]["end"],
                )
            require(
                [g["text"] for g in result["groups"]]
                == sorted(expected, key=lambda t: -expected[t][0]),
                "RANK",
            )
            errors = []
            for g in result["groups"]:
                score, start, end = expected[g["text"]]
                errors.append(abs(score - g["representative"]["score"]))
                require(g["winning_window"] == {"start": start, "end": end}, "INTERVAL")
            require(max(errors) <= 1e-5, "SCORE")
            require(
                api(COLLECTION + "/points/count", {"exact": True}, "POST")["count"]
                == 3,
                "POINT_COUNT",
            )
            receipt = {
                "status": "PASS",
                "scope": "tiny synthetic live Qdrant and pinned USER2 CLI",
                "documents": 3,
                "occurrences": 4,
                "initial_encoded": 2,
                "delta_encoded": 1,
                "delta_reused": 2,
                "rank_and_window_parity": True,
                "max_score_error": max(errors),
                "status_without_model": True,
                "feedback_request_ref_present": True,
                "feedback_write_performed": False,
                "subprocess_wall_seconds": [t1, t2, t3, t4],
            }
    finally:
        if created:
            require(api(COLLECTION, method="DELETE") is True, "DELETE")
        require(inventory() == before, "INVENTORY_RESTORE")
    receipt["collection_inventory_restored"] = True
    return receipt


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
