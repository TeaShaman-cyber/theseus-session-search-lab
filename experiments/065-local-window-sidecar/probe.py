"""Synthetic-only actual CLI, independent grouped window rank audit."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time

from session_search.corpus_store import ingest_artifact
from session_search.local_semantic import readonly, roster, source_groups
from session_search.local_user2 import User2Encoder
from tests.test_corpus_store import _message, _write_capture

donor = runpy.run_path("experiments/064-user2-window-encoding/probe.py")
require, reference, independent_vector, dot = (
    donor[k] for k in ("require", "reference", "independent_vector", "dot")
)
TOLERANCE = 1e-5


def cli(env, *args, error=False):
    started = time.monotonic()
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "session_search.local_semantic",
            "--index",
            "windows.sqlite3",
            *args,
        ],
        env=env,
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
    )
    elapsed = time.monotonic() - started
    if error:
        require(
            proc.returncode != 0
            and not proc.stdout
            and "LOCAL_SEMANTIC_FAILED" in proc.stderr,
            "EXPECTED_REFUSAL",
        )
        return None, elapsed
    require(proc.returncode == 0, "CLI_FAILED")
    return json.loads(proc.stdout), elapsed


def run(model):
    encoder = User2Encoder(model)
    tok = encoder.tokenizer
    prefix = tok("search_document:", add_special_tokens=False)["input_ids"]
    texts = [
        " ".join(
            ["The team reviewed the report."] * 90
            + ["Preserve the archive, do not delete it."]
            + ["The next meeting was scheduled."] * 90
        ),
        "The archive was deleted after the review.",
        " ".join(
            ["Команда проверила отчёт."] * 85
            + ["Архив необходимо сохранить."]
            + ["Следующая встреча назначена."] * 85
        ),
        "Тестирование завершено без ошибок.",
    ]
    queries = [
        "Which instruction says to preserve the archive?",
        "Какая инструкция требует сохранить архив?",
    ]
    with tempfile.TemporaryDirectory(prefix="ss481-window-") as directory:
        root = Path(directory)
        corpus = root / "corpus"
        index_dir = root / "indexes"
        index_dir.mkdir(mode=0o700)
        ingest_artifact(
            _write_capture(
                root / "a.zip",
                "a",
                [
                    _message("a1", texts[0], 1.0),
                    _message("a2", texts[1], 2.0),
                    _message(None, texts[0], 3.0),
                    _message("a3", texts[2], 4.0),
                    _message("a4", texts[3], 5.0),
                ],
            ),
            corpus,
        )
        env = dict(
            os.environ,
            SESSION_SEARCH_LOCAL_CORPUS=str(corpus),
            SESSION_SEARCH_LOCAL_MODEL=str(model),
            SESSION_SEARCH_LOCAL_INDEX_DIR=str(index_dir),
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            TOKENIZERS_PARALLELISM="false",
        )
        receipt, build_s = cli(
            env, "--representation", "windows", "build", "--max-texts", "4"
        )
        require(
            receipt["coverage"] == "COMPLETE_PROJECTION"
            and receipt["indexed_texts"] == 4,
            "INDEX_RECEIPT",
        )
        index = index_dir / "windows.sqlite3"
        require(
            index.stat().st_mode & 0o777 == 0o600
            and all(t.encode() not in index.read_bytes() for t in texts),
            "PRIVATE_INDEX",
        )
        with readonly(corpus / "corpus.sqlite3") as db:
            rows, coverage = roster(db, None, 4)
        require(coverage == "COMPLETE_PROJECTION" and len(rows) == 4, "ROSTER")
        vectors = {}
        for text, row_id in rows:
            full = tok("search_document: " + text, truncation=False, verbose=False)[
                "input_ids"
            ]
            vectors[row_id] = [
                (a, b, independent_vector(encoder, ids))
                for a, b, ids in reference(
                    full, prefix, tok.cls_token_id, tok.sep_token_id
                )
            ]
        require(
            sum(len(v) for v in vectors.values()) == receipt["indexed_windows"],
            "WINDOW_COUNT",
        )
        max_error = 0.0
        search_times = []
        interior_winners = 0
        for query in queries:
            q = encoder.encode([query], query=True)[0]
            expected = []
            for text, row_id in rows:
                scores = [(dot(q, v), a, b) for a, b, v in vectors[row_id]]
                best = max(scores, key=lambda s: (s[0], -s[1]))
                expected.append((best[0], row_id, text, best[1], best[2]))
            expected.sort(key=lambda r: (-r[0], r[1]))
            result, elapsed = cli(
                env, "--representation", "windows", "search", query, "--limit", "4"
            )
            search_times.append(round(elapsed, 6))
            groups = result["groups"]
            require(
                [g["text"] for g in groups] == [r[2] for r in expected], "GROUP_RANK"
            )
            for g, (score, _, _, start, end) in zip(groups, expected, strict=True):
                max_error = max(max_error, abs(g["representative"]["score"] - score))
                require(
                    g["winning_window"] == {"start": start, "end": end},
                    "WINNING_WINDOW",
                )
                interior_winners += int(start > 0)
            with readonly(corpus / "corpus.sqlite3") as db:
                original = source_groups(
                    db,
                    [(g["text"], g["representative"]["score"]) for g in groups],
                    None,
                )
            require(
                original
                == [
                    {k: v for k, v in g.items() if k != "winning_window"}
                    for g in groups
                ],
                "SOURCE_GROUP_PARITY",
            )
            require(sum(g["occurrence_count"] for g in groups) == 5, "OCCURRENCES")
            require(
                any(o["message_id"] is None for g in groups for o in g["occurrences"]),
                "ANONYMOUS",
            )
        require(max_error <= TOLERANCE, "SCORE_PARITY")
        cli(env, "search", queries[0], error=True)
        ingest_artifact(
            _write_capture(
                root / "b.zip", "b", [_message("b", "New accepted note.", 6.0)]
            ),
            corpus,
        )
        cli(env, "--representation", "windows", "search", queries[0], error=True)
        output = {
            "status": "PASS",
            "scope": "synthetic-only actual CLI, independent scalar grouped reference",
            "texts": 4,
            "occurrences": 5,
            "windows": receipt["indexed_windows"],
            "queries": 2,
            "exact_group_rank_and_source_parity": True,
            "winning_interval_parity": True,
            "interior_winners": interior_winners,
            "max_score_error": max_error,
            "stale_and_wrong_representation_refused": True,
            "index_bytes": index.stat().st_size,
            "build_process_s": round(build_s, 6),
            "search_process_s": search_times,
        }
    require(not root.exists(), "FIXTURE_CLEANUP")
    output["fixture_removed"] = True
    return output


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
