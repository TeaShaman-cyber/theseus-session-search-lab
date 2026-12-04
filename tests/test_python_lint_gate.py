import contextlib
import io
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts.verify_python_lint import (
    ROOT,
    advisory_status,
    lint_paths,
    main,
    require_tool,
    tracked_python_paths,
)


class PythonLintGateTest(unittest.TestCase):
    def test_correctness_profile(self):
        cases = [
            ("valid.py", "def answer():\n    return 42\n", 0, None),
            ("undefined.py", "def answer():\n    return missing_name\n", 1, "F821"),
            ("syntax.py", "def broken(\n", 1, "invalid-syntax"),
            ("unused.py", "import pathlib\nvalue = 1\n", 1, "F401"),
            ("explicit_export.py", "from pathlib import Path as Path\n", 0, None),
            (
                "implicit_strings.py",
                "items = ['one'\n    'two', 'three']\n",
                1,
                "ISC004",
            ),
            ("explicit_strings.py", "items = [('one'\n    'two'), 'three']\n", 0, None),
            ("unused_local.py", "def f():\n    value = 1\n    return 2\n", 1, "F841"),
            (
                "adjacent.py",
                "def edges(path):\n    return list(zip(path, path[1:]))\n",
                1,
                "RUF007",
            ),
            (
                "pairwise.py",
                "from itertools import pairwise\ndef edges(path):\n    return list(pairwise(path))\n",
                0,
                None,
            ),
            (
                "unused_unpack.py",
                "def f(pair):\n    first, second = pair\n    return first\n",
                1,
                "RUF059",
            ),
            (
                "intentional_unpack.py",
                "def f(pair):\n    first, _second = pair\n    return first\n",
                0,
                None,
            ),
            (
                "legacy_utc.py",
                "import datetime as dt\nvalue = dt.timezone.utc\n",
                1,
                "UP017",
            ),
            ("utc_alias.py", "import datetime as dt\nvalue = dt.UTC\n", 0, None),
            ("implicit_zip.py", "pairs = list(zip([1], [2]))\n", 1, "B905"),
            ("strict_zip.py", "pairs = list(zip([1], [2], strict=True))\n", 0, None),
            (
                "prefix_zip.py",
                "pairs = list(zip([1, 2], [3], strict=False))\n",
                0,
                None,
            ),
            (
                "late_capture.py",
                "def f():\n    callbacks = []\n    for value in range(3):\n        callbacks.append(lambda: value)\n    return callbacks\n",
                1,
                "B023",
            ),
            (
                "bound_capture.py",
                "def f():\n    callbacks = []\n    for value in range(3):\n        callbacks.append(lambda value=value: value)\n    return callbacks\n",
                0,
                None,
            ),
            (
                "implicit_exception.py",
                "try:\n    int('bad')\nexcept ValueError:\n    raise RuntimeError('invalid')\n",
                1,
                "B904",
            ),
            (
                "explicit_exception.py",
                "try:\n    int('bad')\nexcept ValueError as exc:\n    raise RuntimeError('invalid') from exc\n",
                0,
                None,
            ),
            (
                "redacted_exception.py",
                "try:\n    int('bad')\nexcept ValueError:\n    raise RuntimeError('invalid') from None\n",
                0,
                None,
            ),
            ("mutable_default.py", "def f(items=[]):\n    return items\n", 1, "B006"),
            (
                "duplicate_handler.py",
                "try:\n    pass\nexcept ValueError:\n    pass\nexcept ValueError:\n    pass\n",
                1,
                "B025",
            ),
            (
                "literal_comparison.py",
                "def f(value):\n    return value == None\n",
                1,
                "E711",
            ),
        ]
        with tempfile.TemporaryDirectory() as td:
            for name, source, expected, diagnostic in cases:
                with self.subTest(name=name):
                    path = pathlib.Path(td) / name
                    path.write_text(source)
                    result = lint_paths([path])
                    self.assertEqual(
                        result.returncode, expected, result.stdout + result.stderr
                    )
                    if diagnostic:
                        self.assertIn(diagnostic, result.stdout + result.stderr)
                    self.assertEqual(path.read_text(), source)

    def test_inventory_uses_git_and_includes_staged_python(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "nested").mkdir()
            (root / "nested" / "tracked.py").write_text("value = 1\n")
            (root / "typed.pyi").write_text("value: int\n")
            (root / "untracked.py").write_text("value = 2\n")
            subprocess.run(
                ["git", "add", "nested/tracked.py", "typed.pyi"],
                cwd=root,
                check=True,
            )
            self.assertEqual(
                tracked_python_paths(root),
                [
                    root / "nested" / "tracked.py",
                    root / "typed.pyi",
                ],
            )

    def test_empty_inventory_and_empty_arguments_fail(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            with self.assertRaisesRegex(RuntimeError, "no tracked Python sources"):
                tracked_python_paths(root)
        with self.assertRaisesRegex(RuntimeError, "no source files"):
            lint_paths([])

    def test_advisory_findings_are_distinct_from_tool_failures(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(advisory_status("TEST", 0), 0)
            self.assertEqual(advisory_status("TEST", 1), 0)
            self.assertEqual(advisory_status("TEST", 2), 2)
            self.assertEqual(advisory_status("TEST", -9), 2)
        self.assertIn("TEST_PASS", out.getvalue())
        self.assertIn("TEST_FINDINGS", out.getvalue())
        self.assertIn("TEST_FAILED exit=2", err.getvalue())
        self.assertIn("TEST_FAILED exit=-9", err.getvalue())

    def test_missing_tool_is_an_execution_failure(self):
        with (
            mock.patch(
                "scripts.verify_python_lint.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, ["python", "-m", "mypy"]),
            ),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            require_tool("mypy")

    def test_canonical_qa_wires_python_lint_and_properties(self):
        gate = (ROOT / "tools/dev/check").read_text()
        workflow = (ROOT / ".github/workflows/docs-check.yml").read_text()
        requirements = (ROOT / "requirements-dev.txt").read_text()
        self.assertIn("python3 scripts/verify_python_lint.py", gate)
        self.assertIn("unittest discover -s tests -p 'test_*.py'", gate)
        self.assertIn("run: ./tools/dev/check", workflow)
        self.assertIn("-r requirements-dev.txt", workflow)
        for pin in ("ruff==0.16.8", "mypy==2.3.1", "hypothesis==6.168.0"):
            self.assertIn(pin, requirements.splitlines())

    def test_pipeline_separates_required_failures_advisory_findings_and_execution_errors(
        self,
    ):
        def completed(code, output="", error=""):
            return subprocess.CompletedProcess(["fixture"], code, output, error)

        cases = [
            (1, (), 1, (), ("RUFF_CORRECTNESS_PASS", "MYPY_PASS")),
            (
                0,
                (0, 0, 0),
                0,
                ("RUFF_EXTENDED_PASS", "RUFF_FORMAT_PASS", "MYPY_PASS"),
                (),
            ),
            (
                0,
                (1, 1, 1),
                1,
                ("RUFF_EXTENDED_FINDINGS", "RUFF_FORMAT_FINDINGS", "MYPY_FINDINGS"),
                ("MYPY_PASS",),
            ),
            (0, (2,), 2, ("RUFF_EXTENDED_FAILED",), ("RUFF_FORMAT_PASS", "MYPY_PASS")),
            (0, (0, 2), 2, ("RUFF_FORMAT_FAILED",), ("MYPY_PASS",)),
            (0, (0, 0, 2), 2, ("MYPY_FAILED",), ("MYPY_PASS",)),
        ]
        for gate, stages, expected, present, absent in cases:
            with self.subTest(gate=gate, stages=stages):
                paths = [ROOT / "fixture.py"]
                out, err = io.StringIO(), io.StringIO()
                replies = [
                    completed(code, "diagnostic output\n", "diagnostic stderr\n")
                    for code in stages
                ]
                with (
                    mock.patch("scripts.verify_python_lint.require_tool") as require,
                    mock.patch(
                        "scripts.verify_python_lint.tracked_python_paths",
                        return_value=paths,
                    ),
                    mock.patch(
                        "scripts.verify_python_lint.lint_paths",
                        return_value=completed(gate, "required output\n"),
                    ) as lint,
                    mock.patch(
                        "scripts.verify_python_lint.subprocess.run", side_effect=replies
                    ) as run,
                    contextlib.redirect_stdout(out),
                    contextlib.redirect_stderr(err),
                ):
                    self.assertEqual(main(), expected)
                lint.assert_called_once_with(paths)
                self.assertEqual(
                    require.call_args_list, [mock.call("ruff"), mock.call("mypy")]
                )
                self.assertEqual(run.call_count, len(stages))
                observed = out.getvalue() + err.getvalue()
                self.assertIn("required output", observed)
                for marker in present:
                    self.assertIn(marker, observed)
                for marker in absent:
                    self.assertNotIn(marker, observed)
