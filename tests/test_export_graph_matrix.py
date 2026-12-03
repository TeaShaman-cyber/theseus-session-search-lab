"""Common graph properties with provider-specific encodings and authority rules."""
import copy
import itertools
import unittest

from session_search import chatgpt_export, deepseek_export, xai_export


def encode_mapping(parents, order):
    children = {node: [] for node in parents}
    for node, parent in parents.items():
        if parent is not None:
            children[parent].append(node)
    return {node: {"id": node, "parent": parents[node], "children": children[node]}
            for node in order}


def encode_xai(parents, order):
    mapping = encode_mapping(parents, order)
    return [{"response": {"_id": node, "conversation_id": "synthetic",
                          "parent_response_id": item["parent"], "message": "same text",
                          "children": [{"response_id": child} for child in item["children"]]}}
            for node, item in mapping.items()]


def expected_paths(parents):
    # Independent oracle: follow the generated parent relation, not adapter traversal.
    leaves = sorted(set(parents) - set(parents.values()))
    result = {}
    for leaf in leaves:
        path = [leaf]
        while parents[path[-1]] is not None:
            path.append(parents[path[-1]])
        result[leaf] = list(reversed(path))
    return result


class ExportGraphMatrix(unittest.TestCase):
    def test_generated_rooted_trees_keep_paths_under_input_permutations(self):
        # Every increasing-parent tree on 1..4 labeled vertices, every input order.
        for size in range(1, 5):
            nodes = tuple(str(i) for i in range(size))
            for choices in itertools.product(*(nodes[:i] for i in range(1, size))):
                parents = dict(zip(nodes, (None, *choices), strict=True))
                expected = expected_paths(parents)
                for order in itertools.permutations(nodes):
                    with self.subTest(parents=parents, order=order):
                        mapping = encode_mapping(parents, order)
                        by_id, root, children, leaves, active = chatgpt_export._mapping_graph(
                            {"mapping": mapping, "current_node": next(iter(expected))})
                        self.assertEqual(root, "0")
                        self.assertEqual(leaves, list(expected))
                        self.assertEqual(active, next(iter(expected)))
                        self.assertEqual(set(by_id), set(nodes))
                        self.assertEqual({k: set(v) for k, v in children.items()},
                                         {k: {n for n, p in parents.items() if p == k} for k in nodes})
                        self.assertEqual({leaf: chatgpt_export._path_to_root(by_id, root, leaf)
                                          for leaf in leaves}, expected)
                        self.assertEqual({leaf: [n["id"] for n in path]
                                          for leaf, path in deepseek_export._mapping_paths(mapping)}, expected)
                        responses, source_order, root, children, leaves = xai_export._response_graph(
                            {"id": "synthetic"}, encode_xai(parents, order))
                        self.assertEqual(source_order, list(order))
                        self.assertEqual(root, "0")
                        self.assertEqual(leaves, list(expected))
                        self.assertEqual(set(responses), set(nodes))
                        self.assertEqual({k: set(v) for k, v in children.items()},
                                         {k: {n for n, p in parents.items() if p == k} for k in nodes})
                        self.assertEqual({leaf: xai_export._path_to_root(responses, root, leaf)
                                          for leaf in leaves}, expected)

    def test_disconnected_cycle_and_multiple_roots_are_rejected(self):
        for parents, errors in [
            ({"r": None, "a": "b", "b": "a"},
             ("disconnected mapping", "disconnected mapping", "disconnected response graph")),
            ({"r": None, "a": None}, ("expected one root", "expected one root", "expected one graph root")),
        ]:
            mapping = encode_mapping(parents, parents)
            calls = (
                lambda mapping=mapping: chatgpt_export._mapping_graph({"mapping": mapping, "current_node": "r"}),
                lambda mapping=mapping: deepseek_export._mapping_paths(mapping),
                lambda parents=parents: xai_export._response_graph({"id": "synthetic"}, encode_xai(parents, parents)),
            )
            for call, error in zip(calls, errors, strict=True):
                with self.subTest(parents=parents, error=error):
                    with self.assertRaisesRegex(ValueError, error + "$"):
                        call()

    def test_provider_specific_malformed_graph_contract(self):
        parents = {"r": None, "a": "r"}
        original = encode_mapping(parents, parents)
        chat_cases = [
            (None, "mapping missing"), ({}, "mapping missing"),
            ({"r": 1}, "mapping node must be object"),
            ({"r": {"id": "other", "parent": None}}, "node identity mismatch"),
            ({"r": {"id": "r", "parent": None, "children": [1]}}, "children hint malformed"),
            ({"r": {"id": "r", "parent": None, "children": ["a", "a"]},
              "a": original["a"]}, "children hint inconsistent with parent authority"),
        ]
        for mapping, error in chat_cases:
            with self.subTest(provider="chatgpt", error=error):
                with self.assertRaisesRegex(ValueError, error + "$"):
                    chatgpt_export._mapping_graph({"mapping": mapping, "current_node": "a"})
        for current in (None, [], "absent"):
            with self.assertRaisesRegex(ValueError, "current_node invalid$"):
                chatgpt_export._mapping_graph({"mapping": original, "current_node": current})
        deep_cases = [
            (None, "mapping missing"), ({}, "mapping missing"),
            ({"r": {"id": "other", "parent": None}}, "root identity mismatch"),
            ({"r": original["r"], "a": {"id": "other", "parent": "r", "children": []}},
             "node identity mismatch"),
            ({"r": {"id": "r", "parent": None}}, "children must be list"),
            ({"r": original["r"], "a": {"id": "a", "parent": 1, "children": []}},
             "broken parent link"),
        ]
        for mapping, error in deep_cases:
            with self.subTest(provider="deepseek", error=error):
                with self.assertRaisesRegex(ValueError, error + "$"):
                    deepseek_export._mapping_paths(mapping)
        wrappers = encode_xai(parents, parents)
        for field, value, error in [
            ("_id", None, "response id missing"), ("_id", "r", "duplicate response id"),
            ("message", [], "response message must be string"),
            ("children", {}, "children hint must be list or null"),
            ("children", [1], "malformed children hint"),
            ("children", [{"response_id": 1}], "malformed children hint"),
        ]:
            changed = copy.deepcopy(wrappers)
            changed[1]["response"][field] = value
            with self.subTest(provider="xai", error=error):
                with self.assertRaisesRegex(ValueError, error + "$"):
                    xai_export._response_graph({"id": "synthetic"}, changed)
        for conv, value, error in [
            ({}, wrappers, "conversation id missing"),
            ({"id": "synthetic"}, {}, "responses must be list"),
            ({"id": "synthetic"}, [None], "response wrapper malformed"),
        ]:
            with self.assertRaisesRegex(ValueError, error + "$"):
                xai_export._response_graph(conv, value)
