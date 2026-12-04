"""Measure accepted archive normalization locally; aggregate-only receipt."""

import json
from pathlib import Path
import resource
import subprocess
import sys
import time
import zipfile

from session_search.artifact import ArtifactReadBudget
from session_search.corpus_store import (
    CorpusMutationLock,
    CorpusPaths,
    _normalize_accepted_entry,
    read_accepted_ledger,
)


def require(ok, code):
    if not ok:
        raise RuntimeError(code)


def measure(paths, key, entry):
    budget = ArtifactReadBudget()
    started = time.monotonic()
    bounded = _normalize_accepted_entry(paths, key, entry, read_budget=budget)
    elapsed = time.monotonic() - started
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    require(
        bounded == _normalize_accepted_entry(paths, key, entry), "NORMALIZATION_PARITY"
    )
    return {
        "read_bytes": budget.read_bytes,
        "normalized_messages": len(bounded.messages),
        "wall_s": round(elapsed, 6),
        "peak_rss_kib": peak,
        "exact_parity": True,
    }


def child(root):
    # Source identity remains in the local parent/child pipe, never in the receipt.
    request = json.load(sys.stdin)
    paths = CorpusPaths.from_root(root)
    result = measure(paths, request["key"], request["entry"])
    print(json.dumps(result, sort_keys=True))


def run(root):
    paths = CorpusPaths.from_root(root)
    with CorpusMutationLock(paths, "bounded-artifact-measurement"):
        ledger = read_accepted_ledger(paths)
        admitted = []
        rejected = []
        for key, entry in ledger.items():
            path = paths.artifacts_sha256 / (key + ".zip")
            require(path.stat().st_size == entry["size_bytes"], "ARTIFACT_SIZE")
            budget = ArtifactReadBudget()
            budget.check_file(path)
            with zipfile.ZipFile(path) as archive:
                total = sum(i.file_size for i in archive.infolist())
                try:
                    budget.check_archive(archive)
                except ValueError as exc:
                    rejected.append((total, key, str(exc)))
                else:
                    admitted.append((total, key))
        admitted.sort()
        require(len(admitted) >= 7, "SAMPLE_COVERAGE")
        sample = [("median", admitted[len(admitted) // 2])]
        sample.extend(
            ("largest-" + str(i + 1), item)
            for i, item in enumerate(reversed(admitted[-6:]))
        )
        results = []
        for label, (size, key) in sample:
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), str(root), "--child"],
                input=json.dumps({"key": key, "entry": ledger[key]}),
                text=True,
                capture_output=True,
                timeout=60,
                check=False,
            )
            require(proc.returncode == 0, "SAMPLE_NORMALIZATION_FAILED")
            result = json.loads(proc.stdout)
            results.append({"sample": label, "declared_bytes": size, **result})
        budget = ArtifactReadBudget()
        if rejected:
            _, key, reason = max(rejected)
            try:
                _normalize_accepted_entry(paths, key, ledger[key], read_budget=budget)
            except ValueError as exc:
                require(str(exc) == reason, "REJECTION_PARITY")
            else:
                raise RuntimeError("EXPECTED_REJECTION")
            require(budget.read_bytes == 0, "REJECTION_BEFORE_MEMBER_READ")
    require(not paths.mutation_lock.exists(), "LOCK_RELEASE")
    return {
        "status": "PASS",
        "scope": "local retained accepted archive sample; no retrieval or external transfer",
        "artifacts": len(ledger),
        "admitted": len(admitted),
        "rejected": len(rejected),
        "sample_results": results,
        "peak_rss_kib": max(r["peak_rss_kib"] for r in results),
        "max_wall_s": max(r["wall_s"] for r in results),
        "largest_rejected_before_member_read": bool(rejected),
        "lock_released": True,
    }


if __name__ == "__main__":
    try:
        if len(sys.argv) == 3 and sys.argv[2] == "--child":
            child(Path(sys.argv[1]))
        else:
            print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
    except (ValueError, RuntimeError, OSError, zipfile.BadZipFile) as exc:
        # Never publish corpus paths or private message/artifact identity in errors.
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
