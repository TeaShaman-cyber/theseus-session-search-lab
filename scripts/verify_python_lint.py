#!/usr/bin/env python3
"""Gate tracked Python correctness; expose broader diagnostics without hiding debt."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
ADVISORY_RULES = "B904,B905,PT018,RUF005,SIM105"


def tracked_python_paths(root: pathlib.Path = ROOT) -> list[pathlib.Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py", "*.pyi"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    paths = [root / os.fsdecode(raw) for raw in result.stdout.split(b"\0") if raw]
    if not paths:
        raise RuntimeError("Python lint gate: no tracked Python sources")
    return paths


def lint_paths(paths: list[pathlib.Path]) -> subprocess.CompletedProcess[str]:
    if not paths:
        raise RuntimeError("Python lint gate: no source files supplied")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--config",
            str(ROOT / "ruff.toml"),
            "--no-cache",
            *map(str, paths),
        ],
        cwd=ROOT,
        check=False,
        text=True,
        capture_output=True,
    )


def emit_result(result: subprocess.CompletedProcess[str]) -> None:
    if result.stdout:
        sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)


def advisory_status(label: str, returncode: int) -> int:
    if returncode == 0:
        print(f"{label}_PASS")
        return 0
    if returncode == 1:
        print(f"{label}_FINDINGS (advisory; not a clean result)")
        return 0
    print(f"{label}_FAILED exit={returncode}", file=sys.stderr)
    return 2


def require_tool(module: str) -> None:
    # A missing module also exits 1; probe before interpreting diagnostic exits.
    subprocess.run([sys.executable, "-m", module, "--version"], cwd=ROOT, check=True)


def main() -> int:
    require_tool("ruff")
    require_tool("mypy")
    paths = tracked_python_paths()
    result = lint_paths(paths)
    emit_result(result)
    if result.returncode:
        return result.returncode
    print(f"RUFF_CORRECTNESS_PASS files={len(paths)}", flush=True)

    # Repo Search's broader profile is intentionally advisory until triaged.
    broad = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--isolated",
            "--target-version",
            "py311",
            "--extend-select",
            ADVISORY_RULES,
            "--statistics",
            "--no-cache",
            *map(str, paths),
        ],
        cwd=ROOT,
        check=False,
        text=True,
        capture_output=True,
    )
    emit_result(broad)
    if advisory_status("RUFF_EXTENDED", broad.returncode):
        return 2

    formatting = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "format",
            "--config",
            str(ROOT / "ruff.toml"),
            "--check",
            "--no-cache",
            *map(str, paths),
        ],
        cwd=ROOT,
        check=False,
        text=True,
        capture_output=True,
    )
    if formatting.returncode in (0, 1):
        # Keep the canonical QA log bounded; full file list is available via Ruff.
        print("\n".join(formatting.stdout.splitlines()[-1:]))
        if formatting.stderr:
            sys.stderr.write(formatting.stderr)
    else:
        emit_result(formatting)
    if advisory_status("RUFF_FORMAT", formatting.returncode):
        return 2

    typing = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            str(ROOT / "config/mypy-heavy.ini"),
            "--no-incremental",
            "--cache-dir",
            os.devnull,
            "session_search",
            "scripts",
        ],
        cwd=ROOT,
        check=False,
        text=True,
        capture_output=True,
    )
    emit_result(typing)
    # The qualified typing profile is required; findings and execution failures
    # are distinct nonzero outcomes.
    if typing.returncode == 1:
        print("MYPY_FINDINGS (required; QA blocked)", file=sys.stderr)
        return 1
    return advisory_status("MYPY", typing.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
