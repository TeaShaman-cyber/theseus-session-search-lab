"""Matched #355 artifact normalization experiment; run at repository root."""
import argparse
import ast
import copy
import io
import itertools
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


def source(ref):
    code = subprocess.check_output(
        ["git", "show", f"{ref}:session_search/artifact.py"], text=True
    )
    node = next(n for n in ast.parse(code).body
                if isinstance(n, ast.FunctionDef) and n.name == "normalize_artifact")
    return ast.get_source_segment(code, node)


def build(code, module):
    ns = vars(module).copy()
    exec(compile("from __future__ import annotations\n" + code,
                 "<artifact experiment>", "exec"), ns)
    return ns["normalize_artifact"]


def outcome(function, path):
    try:
        return "ok", function(path)
    except Exception as exc:
        return "error", type(exc).__name__, str(exc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control")
    parser.add_argument("candidate")
    args = parser.parse_args()
    sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "tests")]
    import session_search.artifact as module
    from test_artifact_normalization import detail, write_capture
    from test_artifact_identity_contract import message

    left, right = map(source, (args.control, args.candidate))
    test_path = "tests/test_artifact_identity_contract.py"
    test_code = subprocess.check_output(
        ["git", "show", f"{args.control}:{test_path}"], text=True
    )
    assert test_code == subprocess.check_output(
        ["git", "show", f"{args.candidate}:{test_path}"], text=True
    )
    a, b = build(left, module), build(right, module)
    cases = 0
    variants = [message(None), message(""), message("a"), message("a", "different"),
                message("anon:0"), message("id:anon:0")]
    with tempfile.TemporaryDirectory(prefix="artifact-differential-") as directory:
        path = Path(directory) / "synthetic.zip"
        for size in range(5):
            for sequence in itertools.product(variants, repeat=size):
                for split in range(size + 1):
                    write_capture(path, [
                        ("optional/conversation-1.bin", detail("s", copy.deepcopy(list(sequence[:split])))),
                        ("optional/conversation-2.bin", detail("s", copy.deepcopy(list(sequence[split:])))),
                    ])
                    assert outcome(a, path) == outcome(b, path), (size, split, sequence)
                    cases += 1
    print("DIFFERENTIAL", cases, "cases matched")

    def trial(code):
        with patch.object(module, "normalize_artifact", build(code, module)):
            ns = {"__name__": "artifact_experiment"}
            exec(compile(test_code, "<contract tests>", "exec"), ns)
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(ns["ArtifactIdentityContract"])
            result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
            return result.wasSuccessful()

    mutations = [
        ("anonymous-counter", "anonymous_counter += 1", "anonymous_counter += 0"),
        ("namespace-collision", 'key = f"id:{raw_id}"', 'key = raw_id'),
        ("accept-conflicting-duplicate", "if canonical_digests[key] != canonical_digest:", "if False:"),
        ("duplicate-counter", "duplicate_occurrences += 1", "duplicate_occurrences += 0"),
        ("lose-provenance", "sources.setdefault(key, []).append(", "sources.setdefault(key, [])[:0].append("),
    ]
    for arm, code in (("nested", left), ("flat", right)):
        assert trial(code), arm
        for name, old, new in mutations:
            assert code.count(old) == 1, name
            assert not trial(code.replace(old, new, 1)), (arm, name)
            print("KILLED", arm, name)


if __name__ == "__main__":
    main()
