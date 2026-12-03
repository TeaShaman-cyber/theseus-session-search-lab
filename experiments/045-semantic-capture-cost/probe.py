"""Local-only phase timing of a retained accepted corpus; aggregate output only."""
import json
from pathlib import Path
import signal
import sys
import time
from unittest.mock import patch

from session_search import semantic_generation as generation
from session_search.corpus_store import CorpusPaths


def run(root):
    paths = CorpusPaths.from_root(root)
    if not paths.accepted_ledger.is_dir() or paths.mutation_lock.exists():
        return {"status": "BLOCKED", "reason": "PREFLIGHT"}
    timings = {}

    def timed(name, fn):
        def call(*args, **kwargs):
            start = time.monotonic()
            try:
                return fn(*args, **kwargs)
            finally:
                timings[name] = round(time.monotonic() - start, 3)
        return call

    def expired(*args):
        raise TimeoutError("CAPTURE_BUDGET")

    before = paths.db.stat()
    old_handler = signal.signal(signal.SIGALRM, expired)
    signal.alarm(45)
    start = time.monotonic()
    try:
        with (
            patch.object(generation, "verify_projection_consistency",
                         timed("projection_consistency_s", generation.verify_projection_consistency)),
            patch.object(generation, "read_accepted_ledger",
                         timed("ledger_read_s", generation.read_accepted_ledger)),
            patch.object(generation, "_build_plan",
                         timed("roster_and_identity_s", generation._build_plan)),
        ):
            plan = generation.capture_generation(root)
        result = {"status": "CAPTURED", "occurrences": plan.occurrences,
                  "distinct": len(plan.keys), "currentness": plan.receipt()["currentness"]}
    except Exception as exc:
        result = {"status": "DEGRADED", "error_class": type(exc).__name__}
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)
    after = paths.db.stat()
    return {**result, **timings, "total_s": round(time.monotonic() - start, 3),
            "source_stat_unchanged": (before.st_size, before.st_mtime_ns, before.st_ino)
            == (after.st_size, after.st_mtime_ns, after.st_ino),
            "lock_released": not paths.mutation_lock.exists()}


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True))
