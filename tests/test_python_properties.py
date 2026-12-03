"""Generated cases complement existing example tests; all inputs are synthetic."""

import hashlib
import unittest

from hypothesis import given, settings
from hypothesis import strategies as st

from session_search.artifact_overlap import classify_overlap, set_digest
from session_search.corpus_store import _session_content_delta

PROPERTY_SETTINGS = settings(
    max_examples=1000, derandomize=True, database=None, deadline=None
)
DIGEST_KEYS = st.integers(0, 15).map(
    lambda n: hashlib.sha256(str(n).encode()).hexdigest()
)
SESSION_KEYS = st.sampled_from(["a", "b", "c", "β", "🍵", "текст", "e\u0301", "é"])
FINGERPRINTS = st.dictionaries(
    SESSION_KEYS, st.sampled_from(["0", "1", "2"]), max_size=8
)


class PythonProperties(unittest.TestCase):
    @PROPERTY_SETTINGS
    @given(st.lists(DIGEST_KEYS, max_size=30), st.lists(DIGEST_KEYS, max_size=30))
    def test_overlap_partition(self, a, b):
        left, right = set(a), set(b)
        common = [x for x in sorted(right) if x in left]
        novel = [x for x in sorted(right) if x not in left]
        status = (
            "EMPTY"
            if not right
            else "DISJOINT"
            if not common
            else "PARTIAL_OVERLAP"
            if novel
            else "FULL_OVERLAP"
        )
        result = classify_overlap(left, right)
        self.assertEqual(result["status"], status)
        self.assertEqual(
            (result["candidate_count"], result["overlap_count"], result["novel_count"]),
            (len(right), len(common), len(novel)),
        )
        for key, values in (
            ("candidate", sorted(right)),
            ("overlap", common),
            ("novel", novel),
        ):
            expected = hashlib.sha256(
                "".join(x + "\n" for x in values).encode("ascii")
            ).hexdigest()
            self.assertEqual(result[key + "_set_sha256"], expected)
        self.assertEqual(set_digest(b + b[::-1]), result["candidate_set_sha256"])

    @PROPERTY_SETTINGS
    @given(FINGERPRINTS, FINGERPRINTS)
    def test_session_delta_partition(self, before, after):
        expected = {"added": [], "changed": [], "removed": []}
        for key in sorted(set(before) | set(after)):
            if key not in before:
                expected["added"].append(key)
            elif key not in after:
                expected["removed"].append(key)
            elif before[key] != after[key]:
                expected["changed"].append(key)
        self.assertEqual(_session_content_delta(before, after), expected)
        reverse = _session_content_delta(after, before)
        self.assertEqual(reverse["added"], expected["removed"])
        self.assertEqual(reverse["removed"], expected["added"])
        self.assertEqual(reverse["changed"], expected["changed"])
