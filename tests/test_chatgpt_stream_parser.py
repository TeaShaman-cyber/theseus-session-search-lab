"""Characterize stream grammar, failure precedence and lazy delivery."""
import unittest
from session_search.chatgpt_export import _iter_ijson_array_objects


def parse(events):
    class Parser:
        @staticmethod
        def basic_parse(_fh, *, use_float):
            assert use_float
            return iter(events)
    return _iter_ijson_array_objects(None, Parser)


A=("start_array",None)
Z=("end_array",None)
M=("start_map",None)
E=("end_map",None)
K=("map_key","k")
V=("number",7)


class StreamParserTest(unittest.TestCase):
    def test_nested_values_and_distinct_object_keys(self):
        events=[A,M,K,A,M,K,V,E,A,("null",None),("boolean",True),Z,Z,E,M,K,V,E,Z]
        self.assertEqual(list(parse(events)),[{"k":[{"k":7},[None,True]]},{"k":7}])

    def test_delivers_one_object_without_consuming_next(self):
        def events():
            yield from [A,M,K,V,E]
            raise RuntimeError("next conversation")
        it=parse(events())
        self.assertEqual(next(it),{"k":7})
        with self.assertRaisesRegex(RuntimeError,"next conversation"):
            next(it)

    def test_empty_and_root_errors(self):
        self.assertEqual(list(parse([A,Z])),[])
        for events in ([],[M,E]):
            with self.assertRaisesRegex(ValueError,"conversations member must be array"):
                list(parse(events))
        with self.assertRaisesRegex(ValueError,"conversation must be object"):
            list(parse([A,V,Z]))

    def test_incomplete_and_wrong_close(self):
        for events in ([A],[A,M],[A,M,Z],[A,M,Z,Z],[A,M,K,A,E]):
            with self.assertRaisesRegex(ValueError,"malformed conversations JSON"):
                list(parse(events))

    def test_invalid_map_events(self):
        for events in ([A,M,V],[A,M,K,E],[A,M,K,K],[A,M,K,A,K]):
            with self.assertRaisesRegex(ValueError,"malformed JSON object"):
                list(parse(events))

    def test_duplicate_key_after_nested_value(self):
        with self.assertRaisesRegex(ValueError,"duplicate JSON object key: k"):
            list(parse([A,M,K,A,Z,K,V,E,Z]))

    def test_trailing_and_unknown_event(self):
        it=parse([A,M,E,Z,V])
        self.assertEqual(next(it),{})
        with self.assertRaisesRegex(ValueError,"trailing JSON content"):
            next(it)
        with self.assertRaisesRegex(ValueError,"unsupported JSON event: other"):
            list(parse([A,M,K,("other",None)]))

    def test_deep_nesting_does_not_require_python_recursion(self):
        count=1500
        obj=list(parse([A,M,K]+[A]*count+[V]+[Z]*count+[E,Z]))[0]
        value=obj["k"]
        for _ in range(count):
            self.assertEqual(len(value),1)
            value=value[0]
        self.assertEqual(value,7)
