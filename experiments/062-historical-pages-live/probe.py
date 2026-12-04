"""Synthetic-only actual CLI historical continuation against current strict mode."""

import json
import os
from pathlib import Path
import runpy
import sys
import tempfile

from session_search.corpus_store import ingest_artifact
from session_search.semantic_operator import operator_refresh, operator_search
from session_search.semantic_pages import SNAPSHOT_NAME
from test_corpus_store import _message, _write_capture

donor = runpy.run_path("experiments/059-semantic-pages-live/probe.py")
api, inventory, require, cli = (
    donor[k] for k in ("api", "inventory", "require", "cli")
)
NAME = "theseus-ss477-history-062"
COLLECTION = "/collections/" + NAME


def exercise(root, model):
    corpus, receipts, texts, service, index = donor["prior"]["build_fixture"](
        root, COLLECTION, model
    )
    added = [
        _message(
            "c" + str(i),
            f"Synthetic subsystem {i} report for historical evidence.",
            float(i + 10),
        )
        for i in range(22)
    ]
    added.append(_message(None, texts[0], 40.0))
    ingest_artifact(_write_capture(root / "c.zip", "synthetic-c", added), corpus)
    ready = operator_refresh(corpus, receipts, index, service.execute)
    require(
        (ready["status"], ready["distinct"], ready["occurrences"]) == ("READY", 26, 28),
        "READY",
    )
    expected = operator_search(
        corpus,
        receipts,
        index,
        service.execute,
        texts[0],
        limit=20,
        max_bytes=1048576,
        max_occurrences=512,
    )
    require(
        not expected["output_truncated"] and len(expected["groups"]) == 20, "REFERENCE"
    )
    bare = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "PYTHONPATH", "LANG", "SSL_CERT_FILE", "SSL_CERT_DIR")
        if k in os.environ
    }
    initial = dict(
        bare,
        SESSION_SEARCH_SEMANTIC_RECEIPT_DIR=str(receipts),
        SESSION_SEARCH_QDRANT_COLLECTION_URL=donor["prior"]["BASE"] + COLLECTION,
        SESSION_SEARCH_EMBEDDING_MODE="local",
        SESSION_SEARCH_LOCAL_MODEL=str(model),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        TOKENIZERS_PARALLELISM="false",
    )
    strict, history = root / "strict", root / "historical"
    for path in (strict, history):
        path.mkdir(mode=0o700)
    options = ("--candidate-budget", "20", "--page-size", "5")
    strict_first, _ = cli(
        corpus, strict, "search-start", initial, query=texts[0], extra=options
    )
    first, start_ms = cli(
        corpus,
        history,
        "search-start",
        initial,
        query=texts[0],
        extra=options + ("--source-mode", "historical"),
    )
    require(first["groups"] == strict_first["groups"], "STRICT_FIRST_PARITY")
    groups = []
    sizes = []
    times = []
    page = first
    while True:
        require(
            page["evidence_scope"] == "CAPTURED_ARTIFACT_READBACK"
            and page["verification_level"] == "selected_accepted_artifact_readback"
            and page["projection_currentness"] == "NOT_RECHECKED"
            and page["offset"] == len(groups)
            and page["returned"] <= 5
            and page["group_bytes"] <= 16384,
            "PAGE_CONTRACT",
        )
        groups.extend(page["groups"])
        sizes.append(page["returned"])
        if page["next_cursor"] is None:
            require(page["exhausted"], "EXHAUSTION")
            break
        page, ms = cli(
            corpus,
            history,
            "search-page",
            bare,
            extra=("--cursor", page["next_cursor"]),
        )
        times.append(ms)
    require(groups == expected["groups"] and sizes == [5] * 4, "OPERATOR_PARITY")
    require(
        any(o["message_id"] is None for g in groups for o in g["occurrences"]),
        "ANONYMOUS",
    )
    raw = (history / SNAPSHOT_NAME).read_text()
    require(all(g["text"] not in raw for g in groups), "NO_SOURCE_BODY")
    snapshot_bytes = (history / SNAPSHOT_NAME).stat().st_size
    ingest_artifact(
        _write_capture(
            root / "d.zip",
            "synthetic-d",
            [_message("d1", "New unrelated accepted note.", 50.0)],
        ),
        corpus,
    )
    cli(corpus, strict, "search-page", bare, error="STALE_SOURCE")
    replay, _ = cli(corpus, history, "search-page", bare)
    require(replay == first, "HISTORICAL_AFTER_INGEST")
    for path in (strict, history):
        closed, _ = cli(corpus, path, "search-close", bare)
        require(
            closed == {"status": "CLOSED"} and not (path / SNAPSHOT_NAME).exists(),
            "CLOSE",
        )
    return {
        "status": "PASS",
        "scope": "synthetic-only actual historical CLI",
        "distinct": 26,
        "occurrences": 28,
        "captured_groups": len(groups),
        "captured_occurrences": sum(g["occurrence_count"] for g in groups),
        "page_sizes": sizes,
        "exact_operator_parity": True,
        "strict_first_page_parity": True,
        "historical_replay_after_ingest": True,
        "strict_stale_rejected": True,
        "anonymous_occurrence_preserved": True,
        "snapshot_bytes": snapshot_bytes,
        "page_and_close_without_backend_config": True,
        "snapshots_closed": True,
        "cold_start_ms": start_ms,
        "continuation_process_ms": times,
    }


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
        with tempfile.TemporaryDirectory(prefix="ss477-history-") as directory:
            result = exercise(Path(directory), model)
        require(not Path(directory).exists(), "FIXTURE_CLEANUP")
        result["fixture_removed"] = True
    finally:
        if created:
            require(api(COLLECTION, method="DELETE") is True, "DELETE_TEMP_COLLECTION")
            require(inventory() == before, "INVENTORY_RESTORE")
    result["collection_inventory_restored"] = True
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True))
