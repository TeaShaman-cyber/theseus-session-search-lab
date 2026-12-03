"""DeepSeek mapping invariants, independent of graph traversal implementation."""
import itertools
import unittest

from session_search.deepseek_export import _mapping_paths


def mapping_from_parents(parents):
    return {
        node: {"id": node, "parent": parent,
               "children": [child for child, p in parents.items() if p == node]}
        for node, parent in parents.items()
    }


class DeepSeekGraphContract(unittest.TestCase):
    def test_all_parent_assignments_on_four_distinct_nodes(self):
        nodes = ("r", "a", "b", "c")
        for values in itertools.product((None, *nodes), repeat=len(nodes)):
            parents = dict(zip(nodes, values, strict=True))
            roots = [node for node, parent in parents.items() if parent is None]
            mapping = mapping_from_parents(parents)
            if len(roots) != 1:
                with self.assertRaisesRegex(ValueError, "expected one root$"):
                    _mapping_paths(mapping)
                continue
            root = roots[0]
            paths = {}
            rooted = True
            for node in nodes:
                chain = [node]
                while parents[chain[-1]] is not None:
                    parent = parents[chain[-1]]
                    if parent in chain:
                        rooted = False
                        break
                    chain.append(parent)
                if chain[-1] != root:
                    rooted = False
                if node not in values:
                    paths[node] = list(reversed(chain))
            if not rooted:
                with self.assertRaisesRegex(ValueError, "disconnected mapping$"):
                    _mapping_paths(mapping)
                continue
            actual = _mapping_paths(mapping)
            self.assertEqual([(leaf, [n["id"] for n in path]) for leaf, path in actual],
                             sorted(paths.items()))
            for _, path in actual:
                for node in path:
                    self.assertIs(node, mapping[node["id"]])

    def test_duplicate_children_do_not_duplicate_leaf_paths(self):
        mapping = mapping_from_parents({"r": None, "b": "r", "a": "r"})
        mapping["r"]["children"] = ["b", "a", "b", "a"]
        self.assertEqual([leaf for leaf, _ in _mapping_paths(mapping)], ["a", "b"])

    def test_missing_nonroot_parent_is_not_a_valid_parent_link(self):
        mapping = {"r": {"id": "r", "parent": None, "children": []},
                   "a": {"id": "a", "parent": 42, "children": []}}
        with self.assertRaisesRegex(ValueError, "non-root parent missing$"):
            _mapping_paths(mapping)

    def test_root_back_edge_via_empty_node_id_is_rejected(self):
        # The existing string-coercion rule permits the edge during link
        # validation; the graph traversal must still reject the cycle.
        mapping = {"r": {"id": "r", "parent": None, "children": [""]},
                   "": {"id": "", "parent": "r", "children": ["r"]}}
        with self.assertRaisesRegex(ValueError, "mapping cycle$"):
            _mapping_paths(mapping)

    def test_numeric_child_hint_preserves_existing_string_coercion(self):
        mapping = mapping_from_parents({"r": None, "1": "r"})
        mapping["r"]["children"] = [1]
        [(leaf, path)] = _mapping_paths(mapping)
        self.assertEqual(leaf, "1")
        self.assertEqual([n["id"] for n in path], ["r", "1"])

    def test_single_root_is_a_leaf(self):
        mapping = mapping_from_parents({"r": None})
        self.assertEqual(_mapping_paths(mapping), [("r", [mapping["r"]])])
