"""Characterization of parent-link authority; synthetic data only."""
import itertools
import unittest

from session_search.xai_export import _response_graph


def response(rid, parent=None, children=None):
    return {"response": {"_id": rid, "conversation_id": "c",
                         "parent_response_id": parent, "message": rid,
                         "children": children}}


class ResponseGraphContract(unittest.TestCase):
    def test_null_and_external_anchor_are_roots(self):
        for anchor in (None, "external", ""):
            with self.subTest(anchor=anchor):
                wrappers = [response("b", "r"), response("r", anchor), response("a", "r")]
                by_id, order, root, children, leaves = _response_graph({"id": "c"}, wrappers)
                self.assertEqual(by_id, {x["response"]["_id"]: x["response"] for x in wrappers})
                self.assertEqual(order, ["b", "r", "a"])
                self.assertEqual(root, "r")
                self.assertEqual(children, {"b": [], "r": ["b", "a"], "a": []})
                self.assertEqual(leaves, ["a", "b"])

    def test_malformed_parent_fails_before_root_count(self):
        for parent in (1, False, [], {}, 1.5):
            with self.subTest(parent=parent):
                with self.assertRaisesRegex(ValueError, "^BLOCKED_UNSUPPORTED_XAI_EXPORT: parent_response_id malformed$"):
                    _response_graph({"id": "c"}, [response("r"), response("x", parent)])

    def test_two_external_roots_rejected(self):
        with self.assertRaisesRegex(ValueError, "expected one graph root$"):
            _response_graph({"id": "c"}, [response("r"), response("x", "external")])

    def test_children_hint_cannot_override_parent_authority(self):
        with self.assertRaisesRegex(ValueError, "inconsistent children hint$"):
            _response_graph({"id": "c"}, [
                response("r"), response("a", "r", [{"response_id": "b"}]), response("b", "r")
            ])

    def test_disconnected_cycle_rejected(self):
        with self.assertRaisesRegex(ValueError, "disconnected response graph$"):
            _response_graph({"id": "c"}, [response("r"), response("a", "b"), response("b", "a")])

    def test_empty_graph(self):
        self.assertEqual(_response_graph({"id": "c"}, []), ({}, [], None, {}, []))


    def test_exhaustive_three_node_parent_maps_and_source_orders(self):
        # Independent oracle: each node must reach the single external anchor
        # through at most N parent hops. No child-adjacency traversal.
        ids = ("a", "b", "c")
        for values in itertools.product((None, "outside", *ids), repeat=len(ids)):
            parents = dict(zip(ids, values, strict=True))
            roots = [rid for rid in ids if parents[rid] not in ids]
            error = None
            if len(roots) != 1:
                error = "expected one graph root"
            else:
                root = roots[0]
                for rid in ids:
                    current = rid
                    for _ in ids:
                        if current == root:
                            break
                        current = parents[current]
                    else:
                        error = "disconnected response graph"
                        break
            for order in itertools.permutations(ids):
                with self.subTest(parents=values, order=order):
                    wrappers = [response(rid, parents[rid]) for rid in order]
                    if error:
                        with self.assertRaisesRegex(ValueError, error + "$"):
                            _response_graph({"id": "c"}, wrappers)
                        continue
                    expected_children = {
                        rid: [child for child in order if parents[child] == rid]
                        for rid in order
                    }
                    expected_leaves = sorted(set(ids) - set(values))
                    self.assertEqual(
                        _response_graph({"id": "c"}, wrappers),
                        ({x["response"]["_id"]: x["response"] for x in wrappers},
                         list(order), root, expected_children, expected_leaves),
                    )

    def test_wrapper_and_graph_error_precedence(self):
        root = response("r")
        wrong_conversation = response("x", "r")
        wrong_conversation["response"]["conversation_id"] = "elsewhere"
        wrong_message = response("x", "r")
        wrong_message["response"]["message"] = 42
        cases = [
            (None, [], "conversation id missing"),
            ("c", None, "responses must be list"),
            ("c", [None], "response wrapper malformed"),
            ("c", [response("")], "response id missing"),
            ("c", [root, root], "duplicate response id"),
            ("c", [root, wrong_conversation], "response conversation_id mismatch"),
            ("c", [root, wrong_message], "response message must be string"),
            ("c", [root, response("x", "r", 1)], "children hint must be list or null"),
            ("c", [response("r", 1), wrong_message], "response message must be string"),
            ("c", [response("r", children=[None]), response("x")], "expected one graph root"),
            ("c", [response("r", children=[None]), response("x", "r")], "malformed children hint"),
            ("c", [response("r", children=[{"response_id": "missing"}])], "inconsistent children hint"),
            ("c", [response("r", children=[None]), response("x", "x")], "malformed children hint"),
        ]
        for cid, wrappers, error in cases:
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error + "$"):
                    _response_graph({"id": cid}, wrappers)

    def test_children_hints_are_optional_and_do_not_define_order(self):
        for hints in (None, [], [{"response_id": "a"}],
                      [{"response_id": "a"}, {"response_id": "b"}],
                      [{"response_id": "b"}, {"response_id": "a"},
                       {"response_id": "a"}]):
            with self.subTest(hints=hints):
                wrappers = [response("b", "r"), response("r", children=hints),
                            response("a", "r")]
                _, order, root, children, leaves = _response_graph({"id": "c"}, wrappers)
                self.assertEqual((order, root, children, leaves),
                                 (["b", "r", "a"], "r", {"b": [], "r": ["b", "a"], "a": []}, ["a", "b"]))
