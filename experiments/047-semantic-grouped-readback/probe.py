"""Matched local retained-corpus readback comparison; no source content output."""
import contextlib
import hashlib
import json
from pathlib import Path
import signal
import sys
import time
from unittest.mock import patch

from session_search import semantic_operator as operator
from session_search.corpus_store import CorpusPaths
from session_search.local_semantic import SCOPES, readonly, source_groups
from session_search.semantic_generation import locked_generation


def select_texts(db):
    lo, hi = db.execute("SELECT MIN(row_id), MAX(row_id) FROM messages").fetchone()
    texts = []
    for i in range(8):
        row = db.execute("SELECT text FROM messages WHERE row_id>=? AND " + SCOPES
                         + " ORDER BY row_id LIMIT 1", (lo + (hi-lo)*i//8,)).fetchone()
        if row and row[0].strip() and row[0] not in texts:
            texts.append(row[0])
    return texts


def reference(db, selected):
    """Independent per-candidate counts/readback, same exact evidence contract."""
    groups = []
    for text, score in selected:
        count = db.execute("SELECT COUNT(*) FROM messages WHERE " + SCOPES + " AND text=?",
                           (text,)).fetchone()[0]
        group = source_groups(db, [(text, score)], None)[0]
        if count != group["occurrence_count"]:
            raise ValueError("REFERENCE_COUNT")
        groups.append(group)
    return groups


def measure(corpus, plan, selected, candidates, mode):
    selects = 0

    def trace(sql):
        nonlocal selects
        if sql.lstrip().upper().startswith("SELECT"):
            selects += 1

    @contextlib.contextmanager
    def traced(path):
        with readonly(path) as db:
            db.set_trace_callback(trace)
            yield db

    start = time.monotonic()
    if mode == "individual":
        with traced(CorpusPaths.from_root(corpus).db) as db:
            groups = reference(db, selected)
    else:
        with patch.object(operator, "readonly", traced):
            groups = operator._bounded_source_groups(corpus, plan, candidates, 512, 1048576)
    return groups, {"mode": mode, "wall_s": round(time.monotonic()-start, 3), "selects": selects}


def run(corpus):
    paths = CorpusPaths.from_root(corpus)
    if not paths.accepted_ledger.is_dir() or paths.mutation_lock.exists():
        return {"status": "BLOCKED", "reason": "PREFLIGHT"}

    def expired(*args):
        raise TimeoutError("READBACK_BUDGET")

    before = paths.db.stat()
    old_handler = signal.signal(signal.SIGALRM, expired)
    signal.alarm(90)
    try:
        with locked_generation(corpus, "semantic-grouped-readback-experiment") as plan:
            with readonly(paths.db) as db:
                texts = select_texts(db)
            selected = [(t, 1.0-i/8) for i, t in enumerate(texts)]
            candidates = [{"text_sha": hashlib.sha256(t.encode("utf-8")).hexdigest(), "score": s}
                          for t, s in selected]
            # One matched pair per run, same corpus and candidate set, no output of texts.
            first, a = measure(corpus, plan, selected, candidates, "individual")
            second, b = measure(corpus, plan, selected, candidates, "grouped")
            if first != second or len(second) != len(selected):
                raise ValueError("GROUP_PARITY")
            if a["selects"] != 2*len(selected) or b["selects"] != 2:
                raise ValueError("SCAN_BUDGET")
            result = {"status": "MEASURED", "distinct": len(plan.keys), "occurrences": plan.occurrences,
                      "candidate_count": len(selected), "returned_occurrences": sum(g["occurrence_count"] for g in second),
                      "exact_group_parity": True, "comparisons": [a,b]}
    except Exception as exc:
        result = {"status": "DEGRADED", "error_class": type(exc).__name__}
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)
    after = paths.db.stat()
    return {**result, "source_stat_unchanged": (before.st_size,before.st_mtime_ns,before.st_ino)
            == (after.st_size,after.st_mtime_ns,after.st_ino), "lock_released": not paths.mutation_lock.exists()}


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True))
