"""Characterization of parent-link authority; synthetic data only."""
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
