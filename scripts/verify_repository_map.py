"""Check required parsed paths and navigation across a paginated Dekko artifact."""

import json
from pathlib import Path
import sys

REQUIRED_PATHS = (
    "functions/router/",
    "functions/shard/",
    "session_search/corpus_store.py",
    "session_search/chatgpt_export.py",
    "session_search/deepseek_export.py",
    "session_search/xai_export.py",
    "session_search/speed_booster_export.py",
    "session_search/barn_recovery.py",
    "session_search/shard_integrity.py",
)


def verify_map(root):
    records = json.loads((root / "map.json").read_text(encoding="utf-8"))["files"]
    parsed = {row["path"] for row in records if row["error"] is None}
    pages = [root / "MAP.md", *sorted((root / "map").rglob("*.md"))]
    navigation = "\n".join(page.read_text(encoding="utf-8") for page in pages)
    for path in REQUIRED_PATHS:
        present = (
            any(p.startswith(path) for p in parsed)
            if path.endswith("/")
            else path in parsed
        )
        if not present:
            raise ValueError(f"MAP_PATH_MISSING: {path}")
        if path not in navigation:
            raise ValueError(f"MAP_NAVIGATION_MISSING: {path}")


if __name__ == "__main__":
    if len(sys.argv) != 1:
        print("MAP_ARGUMENTS_UNSUPPORTED", file=sys.stderr)
        raise SystemExit(2)
    verify_map(Path(__file__).resolve().parents[1] / "repository-map")
    print("REPOSITORY_MAP_COVERAGE_PASS")
