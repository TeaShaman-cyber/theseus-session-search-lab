"""Repeatable isolated scope controls for the advisory identity rule."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile


def main() -> None:
    source = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="ast-grep-scope-") as directory:
        root = Path(directory)
        config = root / "qa" / "ast-grep"
        config.mkdir(parents=True)
        shutil.copytree(source / "rules", config / "rules")
        shutil.copy2(source / "sgconfig.yml", config / "sgconfig.yml")
        expected = {"session_search/probe.py", "session_search/nested/probe.py"}
        for path in sorted(expected | {"qa/probe.py", "session_search_other/probe.py"}):
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("identity = hash(message_id)\n", encoding="utf-8")
        result = subprocess.run(
            [
                "npm", "exec", "--yes", "--package=@ast-grep/cli@0.51.3",
                "--", "ast-grep", "scan", "-c", "qa/ast-grep/sgconfig.yml",
                "--json=compact", "session_search", "qa/probe.py", "session_search_other",
            ],
            cwd=root, check=True, capture_output=True, text=True,
        )
        matches = [
            Path(item["file"]).as_posix()
            for item in json.loads(result.stdout)
            if item["ruleId"] == "session-search-process-hash"
        ]
        if sorted(matches) != sorted(expected):
            raise SystemExit(f"Scope mismatch: expected {sorted(expected)}, got {matches}")
        print("AST_SCOPE_PASS: 2 in-scope matches, 2 excluded controls")


if __name__ == "__main__":
    main()
