"""Request-local byte witness feasibility; aggregate-only, no corpus transfer."""
import json
from pathlib import Path
import signal
import sys
import time

from session_search import semantic_generation as generation
from session_search.corpus_store import (
    CorpusMutationLock, CorpusPaths, accepted_entry_digest, read_accepted_ledger,
)
from session_search.local_semantic import source_identity


def witness(paths):
    """Include full ledger entry identities, not merely accepted artifact keys."""
    resolved = paths.db.resolve(strict=True)
    identity = source_identity(resolved)
    ledger = read_accepted_ledger(paths)
    if paths.db.resolve(strict=True) != resolved:
        raise ValueError("SOURCE_CHANGED")
    return resolved, identity, tuple(sorted(
        (key, accepted_entry_digest(value)) for key, value in ledger.items()))


def optional_witness(paths):
    try:
        return witness(paths)
    except ValueError as exc:
        if str(exc) not in ("SOURCE_NOT_QUIESCENT", "SOURCE_CHANGED"):
            raise
        return None


def capture_bound(paths):
    """Caller holds the canonical mutation lock; no persistent witness."""
    before = optional_witness(paths)
    plan = generation._capture_generation_locked(paths)
    after = optional_witness(paths) if before is not None else None
    return plan, before if before == after else None


def recheck_bound(paths, plan, bound):
    """Caller reacquires the lock, retaining it throughout source readback."""
    if bound is not None and optional_witness(paths) == bound:
        return plan, "BYTE_EQUAL"
    current = generation._capture_generation_locked(paths)
    if current != plan:
        raise ValueError("SOURCE_CHANGED")
    return current, "FULL_EQUAL"


def timed(call):
    start, cpu = time.monotonic(), time.process_time()
    value = call()
    return value, {"wall_s": round(time.monotonic()-start, 3),
                   "cpu_s": round(time.process_time()-cpu, 3)}


def measure(paths, mode):
    if mode == "full":
        first, a = timed(lambda: generation._capture_generation_locked(paths))
        second, b = timed(lambda: generation._capture_generation_locked(paths))
        if first != second:
            raise ValueError("PLAN_PARITY")
        return first, {"mode": mode, "captures": [a,b],
                       "wall_s": round(a["wall_s"]+b["wall_s"], 3)}
    before, a = timed(lambda: witness(paths))
    plan, b = timed(lambda: generation._capture_generation_locked(paths))
    after, c = timed(lambda: witness(paths))
    final, d = timed(lambda: witness(paths))
    if before != after or after != final:
        raise ValueError("WITNESS_MISMATCH")
    return plan, {"mode": mode, "capture": b, "witnesses": [a,c,d],
                  "wall_s": round(sum(t["wall_s"] for t in (a,b,c,d)), 3)}


def run(root):
    paths = CorpusPaths.from_root(root)
    if not paths.db.is_file() or not paths.accepted_ledger.is_dir() or paths.mutation_lock.exists():
        return {"status": "BLOCKED", "reason": "PREFLIGHT"}

    def expire(*args):
        raise TimeoutError("BENCH_BUDGET")

    before = paths.db.stat()
    handler = signal.signal(signal.SIGALRM, expire)
    signal.alarm(120)
    comparisons = []
    try:
        with CorpusMutationLock(paths, "semantic-byte-witness-bench"):
            baseline = None
            for mode in ("full","witness","witness","full"):
                plan, measurement = measure(paths, mode)
                if baseline is None:
                    baseline = plan
                if plan != baseline:
                    raise ValueError("PLAN_PARITY")
                comparisons.append(measurement)
        result = {"status": "MEASURED", "comparisons": comparisons,
                  "distinct": len(baseline.keys), "occurrences": baseline.occurrences,
                  "exact_plan_equal": True}
    except Exception as exc:
        result = {"status": "DEGRADED", "error_class": type(exc).__name__,
                  "comparisons": comparisons}
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, handler)
    after = paths.db.stat()
    return {**result, "source_stat_unchanged": (before.st_size,before.st_mtime_ns,before.st_ino)
            == (after.st_size,after.st_mtime_ns,after.st_ino),
            "lock_released": not paths.mutation_lock.exists()}


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True))
