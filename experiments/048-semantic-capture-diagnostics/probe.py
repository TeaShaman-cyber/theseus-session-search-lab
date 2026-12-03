"""Compare generation construction strategies locally; never output source content.

Run with the pinned Python environment from repo root:
PYTHONPATH=. python experiments/048-semantic-capture-diagnostics/probe.py CORPUS
The source transform is an experiment against the exact recorded baseline,
not production code. No persistent caches, indexes or database changes.
"""
import inspect
import json
from pathlib import Path
import shutil
import signal
from statistics import median
import sys
import time

from session_search import semantic_generation as g
from session_search.artifact_overlap import set_digest
from session_search.corpus_store import (
    CorpusMutationLock, CorpusPaths, read_accepted_ledger, verify_projection_consistency,
)

FIELDS = (
    "session_id", "session_title", "session_coverage", "session_coverage_reason",
    "ordinal", "message_id", "local_identity", "canonical_message_sha256", "role",
    "content_type", "search_class", "create_time", "provider_order", "text",
)
SQL = (
    "SELECT m.session_id,s.title AS session_title,s.coverage_state AS session_coverage,"
    "s.coverage_reason AS session_coverage_reason,m.ordinal,m.message_id,m.local_identity,"
    "m.canonical_message_sha256,m.role,m.content_type,m.search_class,m.create_time,"
    "m.provider_order,m.text FROM messages m JOIN sessions s ON s.session_id=m.session_id "
    "WHERE " + g.ELIGIBLE + " ORDER BY m.session_id,m.ordinal,m.local_identity"
)


def variant(kind):
    source = inspect.getsource(g._build_plan)
    if kind == "positional":
        for i, field in enumerate(FIELDS):
            source = source.replace("row['" + field + "']", "row[" + str(i) + "]")
    else:
        start = source.index("        identity = [")
        end = source.index("        occurrence.update", start)
        source = source[:start] + "        identity = [*row[:-1], key]\n" + source[end:]
        source = source.replace("row['text']", "row[-1]")
    namespace = dict(vars(g))
    # Trusted local checked-out baseline only; no corpus or external code evaluation.
    exec(compile(source, "<local-generation-variant>", "exec"), namespace)
    return namespace


def reused_encoder():
    encoder = json.JSONEncoder(sort_keys=True, ensure_ascii=False,
                               separators=(",", ":"), allow_nan=False)
    return lambda value: encoder.encode(value).encode("utf-8")


def scan(paths, digest, mode, positional):
    db = g._readonly(paths.db)
    try:
        if mode.startswith(("positional", "slice")):
            db.row_factory = None
        sql = SQL.replace("FROM messages m JOIN", "FROM messages m NOT INDEXED JOIN") if mode == "table_scan" else SQL
        plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql)]
        start, cpu = time.monotonic(), time.process_time()
        cursor = db.execute(sql)
        if tuple(d[0] for d in cursor.description) != FIELDS:
            raise ValueError("COLUMN_CONTRACT")
        if mode.startswith(("positional", "slice")):
            positional["_stable_bytes"] = reused_encoder() if mode.endswith("_encoder") else g._stable_bytes
            result = positional["_build_plan"](digest, cursor)
        else:
            result = g._build_plan(digest, cursor)
        return result, {"mode": mode, "wall_s": round(time.monotonic()-start, 3),
                        "cpu_s": round(time.process_time()-cpu, 3), "query_plan": plan}
    finally:
        db.close()


def sample_cpu(paths, digest):
    db = g._readonly(paths.db)
    try:
        cursor = db.execute(SQL + " LIMIT 8192")
        if tuple(d[0] for d in cursor.description) != FIELDS:
            raise ValueError("COLUMN_CONTRACT")
        rows, total = [], 0
        for row in cursor:
            total += len(row["text"].encode("utf-8"))
            if total > 16 * 1024 * 1024:
                break
            rows.append(row)
    finally:
        db.close()
    tuples = [tuple(row) for row in rows]
    baseline = g._build_plan(digest, rows)
    alternative = variant("slice")
    timings = []
    for mode in ("named", "slice", "slice_encoder", "slice_encoder", "slice", "named") * 3:
        alternative["_stable_bytes"] = reused_encoder() if mode == "slice_encoder" else g._stable_bytes
        start = time.process_time()
        result = g._build_plan(digest, rows) if mode == "named" else alternative["_build_plan"](digest, tuples)
        elapsed = time.process_time()-start
        if result != baseline:
            raise ValueError("SAMPLE_PLAN_PARITY")
        timings.append({"mode": mode, "cpu_s": round(elapsed, 6)})
    return {"sample_rows": len(rows), "eligible_occurrences": baseline.occurrences,
            "distinct": len(baseline.keys), "runs": timings, "exact_plan_equal": True,
            "median_cpu_s": {mode: median(r["cpu_s"] for r in timings if r["mode"] == mode)
                             for mode in ("named", "slice", "slice_encoder")}}


def run(root, mode):
    paths = CorpusPaths.from_root(root)
    if (not paths.accepted_ledger.is_dir() or paths.mutation_lock.exists()
            or shutil.disk_usage(paths.db.parent).free < 3_000_000_000):
        return {"status": "BLOCKED", "reason": "PREFLIGHT"}

    def expire(*args):
        raise TimeoutError("BENCH_BUDGET")

    before = paths.db.stat()
    handler = signal.signal(signal.SIGALRM, expire)
    signal.alarm(105 if mode != "sample" else 45)
    try:
        with CorpusMutationLock(paths, "semantic-capture-diagnostic"):
            if verify_projection_consistency(root)["status"] != "PROJECTION_CONSISTENT":
                raise ValueError("PROJECTION_NOT_CONSISTENT")
            digest = set_digest(read_accepted_ledger(paths))
            if mode == "sample":
                result = sample_cpu(paths, digest)
            else:
                modes = {"rows": ("named", "positional", "positional_encoder", "named"),
                         "scan": ("indexed", "table_scan", "indexed"),
                         "slice": ("named", "slice_encoder", "slice_encoder", "named")}[mode]
                positional = variant("slice" if mode == "slice" else "positional")
                baseline, comparisons = None, []
                for item in modes:
                    plan, timing = scan(paths, digest, item, positional)
                    if baseline is None:
                        baseline = plan
                    if plan != baseline:
                        raise ValueError("PLAN_PARITY")
                    comparisons.append({**timing, "exact_plan_equal": True})
                result = {"comparisons": comparisons, "distinct": len(baseline.keys),
                          "occurrences": baseline.occurrences}
        result["status"] = "MEASURED"
    except Exception as exc:
        result = {"status": "DEGRADED", "error_class": type(exc).__name__}
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, handler)
    after = paths.db.stat()
    return {**result, "source_stat_unchanged": (before.st_size, before.st_mtime_ns, before.st_ino)
            == (after.st_size, after.st_mtime_ns, after.st_ino),
            "lock_released": not paths.mutation_lock.exists()}


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] not in ("rows", "scan", "sample", "slice"):
        raise SystemExit("usage: probe.py CORPUS rows|scan|sample|slice")
    print(json.dumps(run(Path(sys.argv[1]), sys.argv[2]), sort_keys=True))
