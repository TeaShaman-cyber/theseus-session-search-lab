"""Compare incremental USER2 generation with a clean fresh Qdrant build (#412)."""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
from pathlib import Path
import tempfile
import time

from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider

from session_search.corpus_store import ingest_artifact
from session_search.embedding_service import EmbeddingService
from session_search.local_semantic import RECIPE
from session_search.local_user2 import User2Encoder
from session_search.qdrant_index import QdrantIndex
from session_search.semantic_generation import qualify_generation


HERE = Path(__file__).resolve().parent
HELPER_PATH = HERE.parent / "040-user2-generation-cost" / "probe.py"
RESULT = HERE / "result.json"
INC = "theseus-ss412-user2-inc-041"
FRESH = "theseus-ss412-user2-fresh-041"


def load_helper():
    spec = importlib.util.spec_from_file_location("experiment040", HELPER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("HELPER_LOAD")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require(ok, code):
    if not ok:
        raise ValueError(code)


def timed(fn):
    start = time.monotonic()
    value = fn()
    return value, time.monotonic() - start


def run(model_path):
    h = load_helper()
    before = h.inventory()
    require(INC not in before and FRESH not in before, "COLLECTION_ALREADY_EXISTS")
    created = []
    result = None
    try:
        for name in (INC, FRESH):
            p = "/collections/" + name
            require(
                h.api(p, {"vectors": {"size": 384, "distance": "Dot"}}, "PUT") is True,
                "CREATE",
            )
            created.append(name)
            indexed = h.api(
                p + "/index?wait=true",
                {"field_name": "generations", "field_schema": "keyword"},
                "PUT",
            )
            require(indexed.get("status") == "completed", "INDEX")

        tracers = NoOpTracerProvider()
        meters = NoOpMeterProvider()
        service, model_load_s = timed(
            lambda: EmbeddingService(
                lambda: User2Encoder(model_path),
                tracers.get_tracer("experiment-041"),
                meters.get_meter("experiment-041"),
            )
        )

        def index_for(name):
            p = "/collections/" + name

            def transport(method, path, body):
                return h.api(p + path, body, method)

            return QdrantIndex(
                transport,
                tracers.get_tracer("experiment-041"),
                meters.get_meter("experiment-041"),
            )

        inc = index_for(INC)
        fresh = index_for(FRESH)
        first_texts = [
            f"Synthetic USER2 equivalence document number {i:03}."
            for i in range(130)
        ]
        second_texts = [
            first_texts[7],
            first_texts[128],
            "Synthetic USER2 equivalence newly accepted alpha.",
            "Synthetic USER2 equivalence newly accepted beta.",
            "Synthetic USER2 equivalence newly accepted gamma.",
        ]

        with tempfile.TemporaryDirectory(prefix="ss412-user2-equivalence-041-") as directory:
            root = Path(directory)
            corpus = root / "corpus"
            ingest_artifact(
                h.capture(root / "first.zip", "session-a", first_texts, "Synthetic equivalence A"),
                corpus,
            )
            first, first_s = timed(
                lambda: qualify_generation(corpus, inc, service.execute, batch_size=64)
            )
            require((first["encoded"], first["reused"]) == (130, 0), "FIRST_WORK")

            ingest_artifact(
                h.capture(root / "second.zip", "session-b", second_texts, "Synthetic equivalence B"),
                corpus,
            )
            incremental, incremental_s = timed(
                lambda: qualify_generation(corpus, inc, service.execute, batch_size=128)
            )
            require(
                (incremental["distinct"], incremental["encoded"], incremental["reused"])
                == (133, 3, 130),
                "INCREMENTAL_WORK",
            )

            fresh_result, fresh_s = timed(
                lambda: qualify_generation(corpus, fresh, service.execute, batch_size=128)
            )
            require(
                (fresh_result["distinct"], fresh_result["encoded"], fresh_result["reused"])
                == (133, 133, 0),
                "FRESH_WORK",
            )
            require(
                incremental["generation"] == fresh_result["generation"],
                "GENERATION_IDENTITY",
            )
            generation = incremental["generation"]
            inc_members = inc.members(generation)
            fresh_members = fresh.members(generation)
            require(inc_members == fresh_members and len(inc_members) == 133, "MEMBERSHIP")

            queries = [
                "How does synthetic document reuse work?",
                "Find the newly accepted alpha document.",
                "Which item mentions beta?",
                "Explain the refresh benchmark.",
                "Locate document number 007.",
                "Locate document number 128.",
                "What was accepted in the second session?",
                "Compare old and new synthetic evidence.",
            ]
            query_response, query_s = timed(
                lambda: service.execute(
                    {"recipe": RECIPE, "kind": "query", "texts": queries}
                )
            )
            require(len(query_response["vectors"]) == len(queries), "QUERY_ROSTER")

            max_score_error = 0.0
            exact_set_matches = 0
            canonical_order_matches = 0
            for vector in query_response["vectors"]:
                left = inc.search(vector, generation, limit=10)
                right = fresh.search(vector, generation, limit=10)
                lm = {row["text_sha"]: row["score"] for row in left["candidates"]}
                rm = {row["text_sha"]: row["score"] for row in right["candidates"]}
                require(set(lm) == set(rm), "TOP10_SET")
                exact_set_matches += 1
                for key in lm:
                    error = abs(lm[key] - rm[key])
                    max_score_error = max(max_score_error, error)
                    require(error <= 1e-6, "SCORE_EQUIVALENCE")
                lrank = sorted(lm, key=lambda key: (-lm[key], key))
                rrank = sorted(rm, key=lambda key: (-rm[key], key))
                require(lrank == rrank, "RANK_EQUIVALENCE")
                canonical_order_matches += 1

            for name in (INC, FRESH):
                p = "/collections/" + name
                require(h.api(p + "/points/count", {"exact": True})["count"] == 133, "COUNT")

            result = {
                "schema": "theseus.session-search.experiment-041.v1",
                "source_commit": "8e9cf17496ccdd40aab849d62b130bcc8569e697",
                "recipe": RECIPE,
                "synthetic_only": True,
                "model_load_seconds": round(model_load_s, 3),
                "first_incremental_seconds": round(first_s, 3),
                "refresh_incremental_seconds": round(incremental_s, 3),
                "fresh_current_generation_seconds": round(fresh_s, 3),
                "query_embedding_seconds": round(query_s, 3),
                "current_distinct": 133,
                "incremental_encoded_current_refresh": incremental["encoded"],
                "incremental_reused_current_refresh": incremental["reused"],
                "fresh_encoded_current_generation": fresh_result["encoded"],
                "fresh_reused_current_generation": fresh_result["reused"],
                "membership_exact": True,
                "membership_count": len(inc_members),
                "queries": len(queries),
                "top10_set_matches": exact_set_matches,
                "canonical_top10_order_matches": canonical_order_matches,
                "max_abs_score_error": max_score_error,
                "physical_vectors_each": 133,
            }
            RESULT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    finally:
        existing = h.inventory()
        for name in reversed(created):
            if name in existing:
                require(h.api("/collections/" + name, method="DELETE") is True, "DELETE")
                existing = h.inventory()
        after = h.inventory()
        require(after == before, "INVENTORY_NOT_RESTORED")

    require(result is not None, "NO_RESULT")
    result["cleanup_verified"] = True
    result["inventory_before"] = before
    result["inventory_after"] = after
    RESULT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    run(args.model.resolve(strict=True))
