"""Synthetic counterexamples to a request-local byte witness."""
import json
from pathlib import Path
import sqlite3
import shutil
import tempfile

from probe import capture_bound, recheck_bound, witness
from session_search.corpus_store import CorpusMutationLock, CorpusPaths, ingest_artifact
from session_search.semantic_generation import _capture_generation_locked
from test_corpus_store import _message, _write_capture


def require(ok, label):
    if not ok:
        raise AssertionError(label)


def lock_gap(paths, action, expected):
    with CorpusMutationLock(paths, "synthetic-bound-capture"):
        plan, bound = capture_bound(paths)
    require(bound is not None, "BOUND_MISSING")
    action()
    with CorpusMutationLock(paths, "synthetic-bound-readback"):
        try:
            result, mode = recheck_bound(paths, plan, bound)
        except ValueError as exc:
            require(expected in ("SOURCE_CHANGED", "PROJECTION_NOT_CONSISTENT") and str(exc) == expected, "RECHECK_ERROR")
        else:
            require(mode == expected and result == plan, "RECHECK_MODE")
    require(not paths.mutation_lock.exists(), "GAP_LOCK_RELEASE")


def set_user_version(paths):
    with sqlite3.connect(paths.db) as db:
        db.execute("PRAGMA user_version=2")


def set_title(paths):
    with sqlite3.connect(paths.db) as db:
        db.execute("UPDATE sessions SET title='Changed across lock gap'")


def run():
    passed = []
    with tempfile.TemporaryDirectory(prefix="ss049-witness-") as directory:
        root = Path(directory)
        corpus = root / "corpus"
        paths = CorpusPaths.from_root(corpus)
        source = _write_capture(root / "source.zip", "synthetic",
                                [_message("a", "alpha", 1.0, role="user")], title="Synthetic")
        ingest_artifact(source, corpus)
        with CorpusMutationLock(paths, "synthetic-witness-check"):
            original = witness(paths)
            plan = _capture_generation_locked(paths)
            require(witness(paths) == original, "UNCHANGED")
            passed.append("unchanged")
            ledger = next(paths.accepted_ledger.glob("*.json"))
            raw = ledger.read_bytes()
            entry = json.loads(raw)
            entry["accepted_at"] = "2000-01-01T00:00:00Z"
            ledger.write_text(json.dumps(entry))
            require(witness(paths) != original, "LEDGER_MUTATION")
            ledger.write_bytes(raw)
            require(witness(paths) == original, "LEDGER_RESTORE")
            passed.append("same-membership ledger metadata changed")
            with sqlite3.connect(paths.db) as db:
                db.execute("UPDATE sessions SET title='Changed'")
            require(witness(paths) != original, "SESSION_MUTATION")
            changed = _capture_generation_locked(paths)
            require(changed.generation != plan.generation, "SESSION_GENERATION")
            passed.append("session metadata changed")
            with sqlite3.connect(paths.db) as db:
                db.execute("UPDATE sessions SET title='Synthetic'")
            restored = _capture_generation_locked(paths)
            require(restored == plan, "RESTORED_PLAN")
            stable = witness(paths)
            with sqlite3.connect(paths.db) as db:
                db.execute("PRAGMA user_version=1")
            require(witness(paths) != stable, "BYTE_CHANGE")
            require(_capture_generation_locked(paths) == restored, "LOGICAL_PARITY")
            passed.append("different bytes but equal logical generation")
            for suffix in ("-wal", "-journal", "-shm"):
                sidecar = Path(str(paths.db)+suffix)
                sidecar.touch(exist_ok=False)
                try:
                    try:
                        witness(paths)
                    except ValueError as exc:
                        require(str(exc) == "SOURCE_NOT_QUIESCENT", "SIDECAR_ERROR")
                    else:
                        raise AssertionError("SIDECAR_ACCEPTED")
                finally:
                    sidecar.unlink()
                passed.append("reject "+suffix)
        require(not paths.mutation_lock.exists(), "LOCK_RELEASE")
        passed.append("lock released")
        lock_gap(paths, lambda: None, "BYTE_EQUAL")
        passed.append("unchanged across separate locks")
        lock_gap(paths, lambda: set_user_version(paths), "FULL_EQUAL")
        passed.append("physical-only change falls back to full equality")
        replacement = root / "replacement.sqlite3"
        shutil.copyfile(paths.db, replacement)
        with sqlite3.connect(replacement) as db:
            db.execute("PRAGMA user_version=3")
        lock_gap(paths, lambda: replacement.replace(paths.db), "FULL_EQUAL")
        passed.append("physical replacement falls back to full equality")
        lock_gap(paths, lambda: set_title(paths), "SOURCE_CHANGED")
        passed.append("semantic change across lock gap rejected")
        def modify_ledger():
            entry = json.loads(ledger.read_bytes())
            entry["accepted_at"] = "2000-01-01T00:00:00Z"
            ledger.write_text(json.dumps(entry))
        lock_gap(paths, modify_ledger, "PROJECTION_NOT_CONSISTENT")
        passed.append("ledger mismatch across lock gap rejected")
    return {"status": "PASS", "checks": passed}


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
