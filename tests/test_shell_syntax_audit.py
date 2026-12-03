import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

AUDIT = Path(__file__).resolve().parents[1] / "scripts" / "verify_shell_syntax.py"


class ShellSyntaxAuditTest(unittest.TestCase):
    def audit_repo(self, test_files, *, lint=False, tools=None):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            for rel, content in test_files.items():
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            env = os.environ.copy()
            args = [sys.executable, str(AUDIT)]
            if lint:
                args.append("--lint")
            if tools is not None:
                bin_dir = root / "bin"
                bin_dir.mkdir()
                for name, script in tools.items():
                    target = bin_dir / name
                    target.write_text("#!/bin/sh\n" + script)
                    target.chmod(0o755)
                for name in ("git", "sh", "bash"):
                    executable = shutil.which(name)
                    self.assertIsNotNone(executable)
                    (bin_dir / name).symlink_to(executable)
                env["PATH"] = str(bin_dir)
            return subprocess.run(
                args, cwd=root, env=env, capture_output=True, text=True, check=False
            )

    def test_extensionless_shell_file_syntax_is_checked(self):
        valid = self.audit_repo({"tools/dev/check": "#!/bin/sh\nset -eu\necho ok\n"})
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertIn("SHELL_SYNTAX_CHECKED=1", valid.stdout)

        invalid = self.audit_repo(
            {"tools/dev/check": "#!/bin/sh\nif true; then\n  echo broken\n"}
        )
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("SHELL_SYNTAX_FAILED: tools/dev/check", invalid.stderr)

    def test_extensionless_test_file_is_not_silently_skipped(self):
        result = self.audit_repo(
            {
                "tools/dev/check": "#!/bin/sh\n: \n",
                "tests/test_without_suffix": "def broken(\n",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "UNCLASSIFIED_EXTENSIONLESS_TEST: tests/test_without_suffix", result.stderr
        )

    def test_lint_contract_checks_extensionless_shell_and_yaml_workflows(self):
        files = {
            "tools/dev/check": "#!/bin/sh\necho ok\n",
            ".github/workflows/fixture.yaml": "name: fixture\n",
        }
        tools = {
            "shellcheck": (
                'if [ "$1" = --version ]; then echo "version: 0.11.0"; exit 0; fi\n'
                'test "$1" = --severity=warning && test "$2" = --exclude=SC1090,SC1007 && '
                'test "$3" = -- && test "$4" = tools/dev/check\n'
            ),
            "actionlint": (
                'if [ "$1" = -version ]; then echo 1.7.12; exit 0; fi\n'
                'test "$1" = -no-color && test "$2" = -shellcheck=shellcheck && test "$3" = -pyflakes= && test "$4" = -- && test "$5" = .github/workflows/fixture.yaml\n'
            ),
        }
        tools["zizmor"] = (
            'if [ "$1" = --version ]; then echo "zizmor 1.30.1"; exit 0; fi\n'
            'test "$1" = --offline && test "$2" = --strict-collection && '
            'test "$3" = --no-config && test "$4" = --no-ignores && '
            'test "$5" = --format && test "$6" = plain && test "$7" = .github\n'
        )
        result = self.audit_repo(files, lint=True, tools=tools)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("SHELLCHECK_PASS files=1", result.stdout)
        self.assertIn("ACTIONLINT_PASS files=1", result.stdout)
        self.assertIn("ZIZMOR_PASS", result.stdout)
        for code in (11, 12, 13, 14, 1, 2, 3, 10, 15, 127):
            with self.subTest(zizmor_exit=code):
                fixture = dict(tools)
                fixture["zizmor"] = tools["zizmor"].splitlines()[0] + f"\nexit {code}\n"
                observed = self.audit_repo(files, lint=True, tools=fixture)
                if code in (11, 12, 13):
                    self.assertEqual(observed.returncode, 0)
                    self.assertIn(f"ZIZMOR_FINDINGS exit={code}", observed.stdout)
                elif code == 14:
                    self.assertEqual(observed.returncode, 1)
                    self.assertIn("ZIZMOR_HIGH_FINDINGS exit=14", observed.stderr)
                else:
                    self.assertNotEqual(observed.returncode, 0)
                    self.assertIn(f"ZIZMOR_FAILED exit={code}", observed.stderr)
                self.assertNotIn("ZIZMOR_PASS", observed.stdout)

        for tool, marker in (
            ("shellcheck", "SHELLCHECK_FAILED"),
            ("actionlint", "ACTIONLINT_FAILED"),
        ):
            faulty = dict(tools)
            faulty[tool] = faulty[tool].splitlines()[0] + "\nexit 1\n"
            result = self.audit_repo(files, lint=True, tools=faulty)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(marker, result.stderr)
        for missing in tools:
            result = self.audit_repo(
                files, lint=True, tools={k: v for k, v in tools.items() if k != missing}
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn(f"LINT_TOOL_MISSING: {missing}", result.stderr)
        result = self.audit_repo(
            {**files, "unknown.sh": "echo hi\n"}, lint=True, tools=tools
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SHELL_INTERPRETER_UNKNOWN: unknown.sh", result.stderr)
        wrong = dict(tools, shellcheck='echo "version: 0.0.0"\n')
        result = self.audit_repo(files, lint=True, tools=wrong)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("LINT_TOOL_VERSION_MISMATCH", result.stderr)
        result = self.audit_repo(
            {"tools/dev/check": files["tools/dev/check"]}, lint=True, tools=tools
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ACTIONLINT_NO_WORKFLOWS", result.stderr)


if __name__ == "__main__":
    unittest.main()
