#!/usr/bin/env python3
"""Fail on invalid tracked shell scripts, including extensionless entrypoints."""

import argparse
import shlex
import subprocess
import sys
from pathlib import Path


def shell_interpreter(path: Path) -> str | None:
    with path.open("rb") as source:
        line = source.readline(256)
    if not line.startswith(b"#!"):
        return None
    try:
        parts = shlex.split(line[2:].decode("utf-8").strip())
    except (ValueError, UnicodeDecodeError):
        return None
    if not parts:
        return None
    name = Path(parts[0]).name
    if name == "env":
        # For ordinary env sh / env bash and env -S sh / env -S bash.
        names = [part for part in parts[1:] if part in {"sh", "bash"}]
        name = names[0] if names else ""
    return name if name in {"sh", "bash"} else None


def check_lint_tool(command: list[str], expected_line: str) -> bool:
    try:
        version = subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        print(
            f"LINT_TOOL_MISSING: {command[0]}; run tools/dev/bootstrap-linters",
            file=sys.stderr,
        )
        return False
    if version.returncode or expected_line not in version.stdout.splitlines():
        print(
            f"LINT_TOOL_VERSION_MISMATCH: {command[0]} expected {expected_line}",
            file=sys.stderr,
        )
        return False
    return True


def run_linter(command: list[str], paths: list[str], label: str, root: Path) -> bool:
    result = subprocess.run([*command, *paths], cwd=root, check=False)
    if result.returncode:
        print(f"{label}_FAILED exit={result.returncode}", file=sys.stderr)
        return False
    print(f"{label}_PASS files={len(paths)}")
    return True


def audit_workflow_security(root: Path) -> int:
    if not check_lint_tool(["zizmor", "--version"], "zizmor 1.30.1"):
        return 2
    result = subprocess.run(
        [
            "zizmor",
            "--offline",
            "--strict-collection",
            "--no-config",
            "--no-ignores",
            "--format",
            "plain",
            ".github",
        ],
        cwd=root,
        check=False,
    )
    if result.returncode == 0:
        print("ZIZMOR_PASS")
        return 0
    if result.returncode == 14:
        print("ZIZMOR_HIGH_FINDINGS exit=14", file=sys.stderr)
        return 1
    if result.returncode in (11, 12, 13):
        print(
            f"ZIZMOR_FINDINGS exit={result.returncode} (advisory; not a clean result)"
        )
        return 0
    print(f"ZIZMOR_FAILED exit={result.returncode}", file=sys.stderr)
    return 2


def lint_repository(root: Path, scripts: list[str], workflows: list[str]) -> int:
    if not workflows:
        print("ACTIONLINT_NO_WORKFLOWS", file=sys.stderr)
        return 1
    if not check_lint_tool(["shellcheck", "--version"], "version: 0.11.0"):
        return 2
    if not check_lint_tool(["actionlint", "-version"], "1.7.12"):
        return 2
    if not run_linter(
        ["shellcheck", "--severity=warning", "--exclude=SC1090,SC1007", "--"],
        scripts,
        "SHELLCHECK",
        root,
    ):
        return 1
    if not run_linter(
        ["actionlint", "-no-color", "-shellcheck=shellcheck", "-pyflakes=", "--"],
        workflows,
        "ACTIONLINT",
        root,
    ):
        return 1
    return audit_workflow_security(root)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lint",
        action="store_true",
        help="also run pinned ShellCheck, actionlint and offline Zizmor",
    )
    args = parser.parse_args()
    root = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], text=True
        ).strip()
    )
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).split(b"\0")
    scripts = []
    workflows = []
    errors = []
    for raw in tracked:
        if not raw:
            continue
        relative = Path(raw.decode("utf-8"))
        absolute = root / relative
        is_workflow = relative.parts[:2] == (
            ".github",
            "workflows",
        ) and relative.suffix in {".yml", ".yaml"}
        if not absolute.is_file():
            if args.lint and (is_workflow or relative.suffix == ".sh"):
                errors.append(f"LINT_SOURCE_MISSING: {relative}")
            continue
        if is_workflow:
            workflows.append(str(relative))
        # Reject tests that have no usable extension: suffix-based runners would skip them.
        if (
            relative.parts[0] == "tests"
            and not relative.suffix
            and not relative.name.startswith(".")
        ):
            errors.append(f"UNCLASSIFIED_EXTENSIONLESS_TEST: {relative}")
        interpreter = shell_interpreter(absolute)
        if interpreter:
            scripts.append(str(relative))
            check = subprocess.run(
                [interpreter, "-n", str(absolute)],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            if check.returncode != 0:
                errors.append(
                    f"SHELL_SYNTAX_FAILED: {relative}: {check.stderr.strip()}"
                )
        elif args.lint and relative.suffix == ".sh":
            errors.append(f"SHELL_INTERPRETER_UNKNOWN: {relative}")
    for message in errors:
        print(message, file=sys.stderr)
    print(f"SHELL_SYNTAX_CHECKED={len(scripts)}")
    if not scripts:
        print("SHELL_SYNTAX_NO_SCRIPTS_DISCOVERED", file=sys.stderr)
        return 1
    if errors:
        return 1
    if args.lint:
        return lint_repository(root, scripts, workflows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
