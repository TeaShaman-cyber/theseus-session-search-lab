"""Real local source-link work-budget diagnostic, aggregate-only (#477).

Fixed 20 evenly spaced eligible row IDs; full occurrence groups, not retrieval.
Compare old and candidate operation budgets, then exact actual bounded pages.
"""

import hashlib
import json
from pathlib import Path
import resource
import sys
import time
from unittest.mock import patch
import zipfile

from session_search.artifact import ArtifactReadBudget
from session_search.corpus_store import (
    CorpusMutationLock,
    CorpusPaths,
    verify_projection_consistency,
)
from session_search.local_semantic import readonly, require, source_groups
from session_search.semantic_generation import _optional_byte_witness
from session_search.semantic_history import bind_links, read_rows
from session_search.semantic_operator import _admissible_prefix, _source_counts
from session_search.semantic_pages import _bytes, _layout

MIB = 1024**2
PROPOSED_BYTES = 512 * MIB


def sample_groups(paths):
    with readonly(paths.db) as db:
        ids = [
            r[0]
            for r in db.execute(
                "SELECT row_id FROM messages WHERE search_class IN ('dialogue','evidence') "
                "AND length(CAST(text AS BLOB)) BETWEEN 100 AND 2000 ORDER BY row_id"
            )
        ]
        chosen = [ids[(len(ids) - 1) * i // 19] for i in range(20)]
        texts = [
            db.execute("SELECT text FROM messages WHERE row_id=?", (i,)).fetchone()[0]
            for i in chosen
        ]
        selected = [(t, 0.0) for t in dict.fromkeys(texts)]
        counts = _source_counts(db, [t for t, _ in selected])
        require(
            _admissible_prefix(selected, counts, 512, MIB) == selected, "CAPTURE_BUDGET"
        )
        groups = source_groups(db, selected, None)
    require(len(groups) == len(selected) and len(_bytes(groups)) <= MIB, "GROUP_ROSTER")
    return groups


def rows_for(groups):
    return [
        {
            "group": {k: v for k, v in g.items() if k != "text"},
            "text_chars": len(g["text"]),
            "text_sha256": hashlib.sha256(g["text"].encode()).hexdigest(),
            "group_bytes": len(_bytes(g)),
        }
        for g in groups
    ]


def inventory(paths, rows):
    keys = {link["artifact_sha256"] for row in rows for link in row["source_links"]}
    sizes = []
    for key in keys:
        path = paths.artifacts_sha256 / (key + ".zip")
        with zipfile.ZipFile(path) as archive:
            ArtifactReadBudget().check_archive(archive)
            sizes.append(
                (path.stat().st_size, sum(m.file_size for m in archive.infolist()))
            )
    return {
        "distinct_artifacts": len(keys),
        "compressed_bytes": sum(x[0] for x in sizes),
        "member_read_upper_bound": 2 * sum(x[1] for x in sizes),
    }


def measured_read(paths, rows, expected, budget):
    start = time.monotonic()
    with patch(
        "session_search.semantic_history.ArtifactReadBudget", return_value=budget
    ):
        observed = read_rows(paths, rows)
    require(observed == expected, "TEXT_PARITY")
    return {
        "artifacts": budget.artifacts,
        "charged_member_bytes": budget.read_bytes,
        "charged_compressed_bytes": 64 * MIB - budget.remaining_compressed_bytes,
        "wall_s": round(time.monotonic() - start, 6),
        "exact_parity": True,
    }


def run(root):
    paths = CorpusPaths.from_root(root)
    with CorpusMutationLock(paths, "historical-read-budget-diagnostic"):
        require(
            verify_projection_consistency(root)["status"] == "PROJECTION_CONSISTENT",
            "PROJECTION",
        )
        before = _optional_byte_witness(paths)
        require(before is not None, "WITNESS")
        groups = sample_groups(paths)
        rows = rows_for(groups)
        started = time.monotonic()
        bind_links(paths, groups, rows, dict(before[2]))
        binding_s = time.monotonic() - started
        sizing = inventory(paths, rows)
        old = ArtifactReadBudget()
        try:
            measured_read(paths, rows, [g["text"] for g in groups], old)
        except ValueError as exc:
            require(str(exc) == "ARTIFACT_READ_BUDGET", "UNEXPECTED_OLD_FAILURE")
        else:
            raise RuntimeError("OLD_BUDGET_NOT_EXHAUSTED")
        # Distinct experimental arm, never an automatic retry of a real operation.
        new = measured_read(
            paths,
            rows,
            [g["text"] for g in groups],
            ArtifactReadBudget(remaining_bytes=PROPOSED_BYTES),
        )
        pages = []
        for start, end in _layout(rows, 5, 256, 16384):
            require(end > start, "PAGE_BLOCKED")
            receipt = measured_read(
                paths,
                rows[start:end],
                [g["text"] for g in groups[start:end]],
                ArtifactReadBudget(remaining_bytes=PROPOSED_BYTES),
            )
            pages.append({"groups": end - start, **receipt})
        require(sum(p["groups"] for p in pages) == len(groups), "PAGE_ROSTER")
        require(_optional_byte_witness(paths) == before, "SOURCE_CHANGED")
    require(not paths.mutation_lock.exists(), "LOCK_RELEASE")
    return {
        "status": "PASS",
        "scope": "fixed evenly spaced 20 eligible row IDs, full source groups; source readback not ranking",
        "groups": len(groups),
        "occurrences": sum(g["occurrence_count"] for g in groups),
        **sizing,
        "binding_s": round(binding_s, 6),
        "old_budget_bytes": 64 * MIB,
        "old_budget_rejected": True,
        "old_charged_bytes": old.read_bytes,
        "old_attempts": old.artifacts,
        "proposed_budget_bytes": PROPOSED_BYTES,
        "proposed_capture": new,
        "pages": pages,
        "peak_process_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "source_unchanged": True,
        "lock_released": True,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
    except (ValueError, RuntimeError, OSError) as exc:
        code = str(exc)
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "code": code
                    if code.isascii()
                    and code.isupper()
                    and len(code) < 80
                    and code.replace("_", "").isalnum()
                    else type(exc).__name__,
                }
            )
        )
        raise SystemExit(1) from None
