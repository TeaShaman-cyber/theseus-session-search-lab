"""Synthetic-only live CLI continuation on the existing Qdrant lab."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

from session_search.corpus_store import ingest_artifact
from session_search.semantic_operator import operator_refresh, operator_search
from session_search.semantic_pages import SNAPSHOT_NAME
from test_corpus_store import _message, _write_capture

prior = runpy.run_path("experiments/044-semantic-search-live/probe.py")
api, inventory, require, timed = (
    prior[k] for k in ("api", "inventory", "require", "timed")
)
NAME = "theseus-ss470-pages-059"
COLLECTION = "/collections/" + NAME


def cli(corpus, snapshot, command, env, *, query="", extra=(), error=None):
    process, elapsed = timed(
        lambda: subprocess.run(
            [
                sys.executable,
                "-m",
                "session_search.semantic_operator",
                "--corpus",
                str(corpus),
                command,
                "--snapshot-dir",
                str(snapshot),
                *extra,
            ],
            input=query,
            text=True,
            capture_output=True,
            env=env,
            timeout=90,
            check=False,
        )
    )
    if error is not None:
        require(
            process.returncode != 0
            and not process.stdout
            and process.stderr.strip() == "SEMANTIC_OPERATOR_FAILED:" + error,
            "CLI_REJECTION",
        )
        return None, elapsed
    if process.returncode != 0:
        raise RuntimeError(
            f"CLI_FAILED:{command}:{process.returncode}:{process.stderr[-500:]}"
        )
    require(
        not any(
            line.startswith("SEMANTIC_OPERATOR_FAILED:")
            for line in process.stderr.splitlines()
        ),
        "CLI_FAILED",
    )
    return json.loads(process.stdout), elapsed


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
        with tempfile.TemporaryDirectory(prefix="ss470-live-") as directory:
            root = Path(directory)
            corpus, receipts, texts, service, index = prior["build_fixture"](
                root, COLLECTION, model
            )
            added = [
                _message(
                    "c" + str(i),
                    f"Synthetic subsystem {i} report for integration verification.",
                    float(i + 10),
                )
                for i in range(22)
            ]
            added.append(_message(None, texts[0], 40.0))
            ingest_artifact(
                _write_capture(root / "c.zip", "synthetic-c", added), corpus
            )
            snapshot = root / "snapshots"
            snapshot.mkdir(mode=0o700)
            ready = operator_refresh(corpus, receipts, index, service.execute)
            require(
                (ready["status"], ready["distinct"], ready["occurrences"])
                == ("READY", 26, 28),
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
                not expected["output_truncated"] and len(expected["groups"]) == 20,
                "REFERENCE",
            )
            require(
                any(
                    o["message_id"] is None
                    for g in expected["groups"]
                    for o in g["occurrences"]
                ),
                "ANONYMOUS_REFERENCE",
            )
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
                SESSION_SEARCH_QDRANT_COLLECTION_URL=prior["BASE"] + COLLECTION,
                SESSION_SEARCH_EMBEDDING_MODE="local",
                SESSION_SEARCH_LOCAL_MODEL=str(model),
                HF_HUB_OFFLINE="1",
                TRANSFORMERS_OFFLINE="1",
                TOKENIZERS_PARALLELISM="false",
            )
            first, start_ms = cli(
                corpus,
                snapshot,
                "search-start",
                initial,
                query=texts[0],
                extra=("--candidate-budget", "20", "--page-size", "5"),
            )
            replay, _ = cli(corpus, snapshot, "search-page", bare)
            require(first == replay, "REPLAY")
            page = first
            groups = list(page["groups"])
            sizes = [page["returned"]]
            times = []
            while page["next_cursor"] is not None:
                page, elapsed = cli(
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
                    "PAGE_BUDGET",
                )
                groups.extend(page["groups"])
                sizes.append(page["returned"])
                times.append(elapsed)
            require(page["exhausted"] and groups == expected["groups"], "EXACT_ROSTER")
            raw = (snapshot / SNAPSHOT_NAME).read_text()
            require(all(t not in raw for t in texts), "SOURCE_BODY_STORED")
            snapshot_bytes = (snapshot / SNAPSHOT_NAME).stat().st_size
            ingest_artifact(
                _write_capture(
                    root / "d.zip",
                    "synthetic-d",
                    [_message("d1", "New accepted note.", 50.0)],
                ),
                corpus,
            )
            cli(corpus, snapshot, "search-page", bare, error="STALE_SOURCE")
            closed, _ = cli(corpus, snapshot, "search-close", bare)
            require(
                closed == {"status": "CLOSED"}
                and not (snapshot / SNAPSHOT_NAME).exists(),
                "CLOSE",
            )
            output = {
                "status": "PASS",
                "scope": "synthetic-only actual CLI",
                "distinct": 26,
                "occurrences": 28,
                "captured_groups": len(groups),
                "captured_occurrences": sum(g["occurrence_count"] for g in groups),
                "page_sizes": sizes,
                "first_page_replay": True,
                "exact_reference_parity": True,
                "anonymous_occurrence_preserved": True,
                "page_and_close_without_backend_config": True,
                "stale_source_rejected": True,
                "snapshot_closed": True,
                "snapshot_bytes": snapshot_bytes,
                "cold_start_ms": start_ms,
                "continuation_process_ms": times,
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
