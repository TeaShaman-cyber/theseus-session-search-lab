"""Reproduce #355 paired differential and targeted mutation experiment.

Run from repository root on the experimental branch. Synthetic data only.
No production function is modified on disk.
"""
import argparse
import ast
import copy
import io
import itertools
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


def function_source(ref):
    source = subprocess.check_output(
        ["git", "show", f"{ref}:session_search/xai_export.py"], text=True
    )
    node = next(n for n in ast.parse(source).body
                if isinstance(n, ast.FunctionDef) and n.name == "_response_graph")
    return ast.get_source_segment(source, node)


def build(source):
    namespace = {}
    exec(compile(source, "<graph experiment>", "exec"), namespace)
    return namespace["_response_graph"]


def stats(source):
    nodes = list(ast.walk(ast.parse(source).body[0]))
    return {
        "if": sum(isinstance(n, ast.If) for n in nodes),
        "if_with_else": sum(isinstance(n, ast.If) and bool(n.orelse) for n in nodes),
        "continue": sum(isinstance(n, ast.Continue) for n in nodes),
        "lines": len(source.splitlines()),
    }


def outcome(function, args):
    try:
        return ("ok", function(*copy.deepcopy(args)))
    except Exception as exc:
        return ("error", type(exc).__name__, str(exc))


def differential(left, right):
    count = 0
    for size in range(4):
        ids = [str(i) for i in range(size)]
        parents = [None, "external", "", 1, False, [], {}] + ids
        for choices in itertools.product(parents, repeat=size):
            wrappers = [{"response": {"_id": rid, "conversation_id": "c",
                                      "parent_response_id": parent, "message": rid,
                                      "children": None}}
                        for rid, parent in zip(ids, choices)]
            for order in itertools.permutations(wrappers):
                args = ({"id": "c"}, list(order))
                assert outcome(left, args) == outcome(right, args), args
                count += 1
    return count


MUTATIONS = [
    ("skip-internal-parent", "isinstance(parent, str) and parent in by_id", "False"),
    ("reject-external-anchor", "parent is None or isinstance(parent, str)", "parent is None"),
    ("reject-null-root", "parent is None or isinstance(parent, str)", "isinstance(parent, str)"),
    ("accept-malformed-parent", "parent is None or isinstance(parent, str)", "True"),
    ("ignore-child-hint", 'child is None or child.get("parent_response_id") != rid', "False"),
    ("ignore-disconnected", "seen != set(by_id)", "False"),
]
GUARD_ONLY = [
    ("missing-child-continue", "children[parent].append(rid)\n            continue",
     "children[parent].append(rid)"),
    ("missing-root-continue", "roots.append(rid)\n            continue", "roots.append(rid)"),
]


def trial(source, test_source):
    import session_search.xai_export as module
    with patch.object(module, "_response_graph", build(source)):
        namespace = {"__name__": "experiment_tests"}
        exec(compile(test_source, "<contract tests>", "exec"), namespace)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(namespace["ResponseGraphContract"])
        return unittest.TextTestRunner(stream=io.StringIO()).run(suite).wasSuccessful()


def check_mutants(name, source, test_source, mutations):
    assert trial(source, test_source), f"unmutated {name} failed"
    for label, old, new in mutations:
        assert source.count(old) == 1, label
        assert not trial(source.replace(old, new, 1), test_source), label
        print("KILLED", name, label)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control")
    parser.add_argument("candidate")
    args = parser.parse_args()
    sys.path.insert(0, str(Path.cwd()))
    left, right = map(function_source, (args.control, args.candidate))
    tests = subprocess.check_output(
        ["git", "show", f"{args.control}:tests/test_xai_response_graph_contract.py"], text=True
    )
    assert tests == subprocess.check_output(
        ["git", "show", f"{args.candidate}:tests/test_xai_response_graph_contract.py"], text=True
    ), "test population changed"
    print("STRUCTURE", stats(left), stats(right))
    print("DIFFERENTIAL", differential(build(left), build(right)), "cases matched")
    check_mutants("else", left, tests, MUTATIONS)
    check_mutants("guard", right, tests, MUTATIONS)
    check_mutants("guard-only", right, tests, GUARD_ONLY)


if __name__ == "__main__":
    main()
