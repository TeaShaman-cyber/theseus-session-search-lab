"""Synthetic-only exact depth50 and CLI continuation qualification (#473)."""

import math
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile

from session_search.corpus_store import CorpusPaths, ingest_artifact
from session_search.local_semantic import RECIPE, readonly, source_groups
from session_search.semantic_generation import capture_generation
from session_search.semantic_operator import operator_refresh
from test_corpus_store import _message, _write_capture

donor = runpy.run_path("experiments/059-semantic-pages-live/probe.py")
api, inventory, require, cli = (
    donor[k] for k in ("api", "inventory", "require", "cli")
)
NAME = "theseus-ss473-depth-060"
COLLECTION = "/collections/" + NAME
TOLERANCE = 1e-5


def independent_scores(plan, service, query):
    q = service.execute({"recipe": RECIPE, "kind": "query", "texts": [query]})[
        "vectors"
    ][0]
    scores = {}
    for offset in range(0, len(plan.texts), 8):
        batch = list(plan.texts[offset : offset + 8])
        vectors = service.execute(
            {"recipe": RECIPE, "kind": "document", "texts": batch}
        )["vectors"]
        for text, vector in zip(batch, vectors, strict=True):
            scores[text] = math.fsum(a * b for a, b in zip(q, vector, strict=True))
    require(len(scores) == len(plan.keys), "REFERENCE_ROSTER")
    return scores


def verify_rank(groups, scores):
    observed = [scores[g["text"]] for g in groups]
    expected = sorted(scores.values(), reverse=True)[:50]
    require(
        len(groups) == len({g["text"] for g in groups}) == len(expected) == 50, "ROSTER"
    )
    # Equivalent scores within the existing tolerance need no arbitrary tie order.
    errors = [abs(a - b) for a, b in zip(observed, expected, strict=True)]
    score_errors = [
        abs(scores[g["text"]] - g["representative"]["score"]) for g in groups
    ]
    require(max(errors + score_errors) <= TOLERANCE, "EXACT_RANK")
    return max(errors), max(score_errors)


def run(model):
    before = inventory()
    require(NAME not in before, "COLLECTION_EXISTS")
    created = False
    try:
        require(
            api(COLLECTION, {"vectors": {"size": 384, "distance": "Dot"}}, "PUT")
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
        with tempfile.TemporaryDirectory(prefix="ss473-live-") as directory:
            root = Path(directory)
            corpus, receipts, texts, service, index = donor["prior"]["build_fixture"](
                root, COLLECTION, model
            )
            added = [
                _message(
                    "c" + str(i),
                    f"Synthetic integration subsystem {i}: verify report and test evidence.",
                    float(i + 10),
                )
                for i in range(52)
            ]
            added.append(_message(None, texts[0], 80.0))
            ingest_artifact(
                _write_capture(root / "c.zip", "synthetic-c", added), corpus
            )
            snapshot = root / "snapshots"
            snapshot.mkdir(mode=0o700)
            ready = operator_refresh(corpus, receipts, index, service.execute)
            require(
                (ready["status"], ready["distinct"], ready["occurrences"])
                == ("READY", 56, 58),
                "READY",
            )
            plan = capture_generation(corpus)
            scores = independent_scores(plan, service, texts[0])
            bare = {
                k: os.environ[k]
                for k in (
                    "PATH",
                    "HOME",
                    "PYTHONPATH",
                    "LANG",
                    "SSL_CERT_FILE",
                    "SSL_CERT_DIR",
                )
                if k in os.environ
            }
            initial = dict(
                bare,
                SESSION_SEARCH_SEMANTIC_RECEIPT_DIR=str(receipts),
                SESSION_SEARCH_QDRANT_COLLECTION_URL=donor["prior"]["BASE"]
                + COLLECTION,
                SESSION_SEARCH_EMBEDDING_MODE="local",
                SESSION_SEARCH_LOCAL_MODEL=str(model),
                HF_HUB_OFFLINE="1",
                TRANSFORMERS_OFFLINE="1",
                TOKENIZERS_PARALLELISM="false",
            )
            page, start_ms = cli(
                corpus,
                snapshot,
                "search-start",
                initial,
                query=texts[0],
                extra=("--candidate-budget", "50", "--page-size", "5"),
            )
            first = page
            groups = list(page["groups"])
            sizes = [page["returned"]]
            elapsed = []
            while page["next_cursor"] is not None:
                page, ms = cli(
                    corpus,
                    snapshot,
                    "search-page",
                    bare,
                    extra=("--cursor", page["next_cursor"]),
                )
                require(
                    page["offset"] == len(groups)
                    and page["group_bytes"] <= 16384
                    and page["returned"] <= 5,
                    "PAGE_BOUND",
                )
                groups.extend(page["groups"])
                sizes.append(page["returned"])
                elapsed.append(ms)
            require(page["exhausted"] and sizes == [5] * 10, "EXHAUSTION")
            rank_error, score_error = verify_rank(groups, scores)
            selected = [(g["text"], g["representative"]["score"]) for g in groups]
            with readonly(CorpusPaths.from_root(corpus).db) as db:
                require(source_groups(db, selected, None) == groups, "SOURCE_PARITY")
            require(
                any(o["message_id"] is None for g in groups for o in g["occurrences"]),
                "ANONYMOUS",
            )
            replay, _ = cli(corpus, snapshot, "search-page", bare)
            require(replay == first, "REPLAY")
            closed, _ = cli(corpus, snapshot, "search-close", bare)
            require(closed == {"status": "CLOSED"}, "CLOSE")
            output = {
                "status": "PASS",
                "scope": "synthetic-only actual CLI, exact scalar scores",
                "distinct": 56,
                "occurrences": 58,
                "captured_groups": len(groups),
                "captured_occurrences": sum(g["occurrence_count"] for g in groups),
                "page_sizes": sizes,
                "max_rank_score_delta": rank_error,
                "max_score_error": score_error,
                "exact_source_group_parity": True,
                "first_page_replay": True,
                "page_and_close_without_backend_config": True,
                "snapshot_closed": True,
                "cold_start_ms": start_ms,
                "continuation_process_ms": elapsed,
            }
        require(not root.exists(), "FIXTURE_CLEANUP")
        output["fixture_removed"] = True
    finally:
        if created:
            require(api(COLLECTION, method="DELETE") is True, "DELETE_TEMP_COLLECTION")
            require(inventory() == before, "INVENTORY_RESTORE")
    output["collection_inventory_restored"] = True
    return output


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True))
