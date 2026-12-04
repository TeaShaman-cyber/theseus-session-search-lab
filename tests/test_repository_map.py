"""A compact map is navigation, not an exhaustive source inventory."""

import json
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest

from scripts.verify_repository_map import REQUIRED_PATHS, verify_map


class RepositoryMapTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "map").mkdir()
        self.paths = [p + "core.mjs" if p.endswith("/") else p for p in REQUIRED_PATHS]
        self.records = [{"path": p, "error": None} for p in self.paths]
        (self.root / "MAP.md").write_text("Compact summary\n", encoding="utf-8")
        (self.root / "map" / "detail.md").write_text(
            "\n".join(self.paths), encoding="utf-8"
        )

    def verify(self):
        (self.root / "map.json").write_text(
            json.dumps({"files": self.records}), encoding="utf-8"
        )
        verify_map(self.root)

    def test_cli_rejects_external_artifact_path(self):
        script = (
            Path(__file__).resolve().parents[1] / "scripts/verify_repository_map.py"
        )
        (self.root / "map.json").write_text(
            json.dumps({"files": self.records}), encoding="utf-8"
        )
        result = subprocess.run(
            [sys.executable, str(script), str(self.root)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("MAP_ARGUMENTS_UNSUPPORTED", result.stderr)

    def test_paginated_map_covers_required_modules(self):
        self.verify()

    def test_required_file_absent_from_machine_map(self):
        self.records[-1]["path"] += ".bak"
        with self.assertRaisesRegex(
            ValueError, "MAP_PATH_MISSING: session_search/shard_integrity.py"
        ):
            self.verify()

    def test_parser_error_is_not_coverage(self):
        self.records[-1]["error"] = "not parsed"
        with self.assertRaisesRegex(
            ValueError, "MAP_PATH_MISSING: session_search/shard_integrity.py"
        ):
            self.verify()

    def test_directory_requires_a_parsed_member(self):
        original = self.records[0]
        for replacement in (
            [],
            [{**original, "error": "not parsed"}],
            [{"path": "functions/router-extra/core.mjs", "error": None}],
        ):
            with self.subTest(replacement=replacement):
                self.records = replacement + [
                    {"path": p, "error": None} for p in self.paths[1:]
                ]
                with self.assertRaisesRegex(
                    ValueError, "MAP_PATH_MISSING: functions/router/"
                ):
                    self.verify()

    def test_missing_navigation_page_is_detected(self):
        (self.root / "map" / "detail.md").unlink()
        with self.assertRaisesRegex(ValueError, "MAP_NAVIGATION_MISSING"):
            self.verify()

    def test_unrelated_unsupported_grammar_does_not_fail(self):
        self.records.append({"path": "sql/example.sql", "error": "grammar missing"})
        self.verify()


if __name__ == "__main__":
    unittest.main()
