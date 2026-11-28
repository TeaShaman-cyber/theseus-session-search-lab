"""Synthetic identity and provenance characterization for experiment #355."""
import copy
import pathlib
import tempfile
import unittest

from session_search.artifact import normalize_artifact
from test_artifact_normalization import detail, write_capture


def message(mid, text="same"):
    result = {"author": {"role": "user"}, "content": {"content_type": "text", "parts": [text]}}
    if mid is not None:
        result["id"] = mid
    return result


class ArtifactIdentityContract(unittest.TestCase):
    def test_equal_text_does_not_merge_distinct_or_anonymous_occurrences(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_capture(pathlib.Path(directory) / "a.zip", [
                ("optional/conversation-1.bin", detail("s", [
                    message("anon:0"), message(None), message("id:anon:0"), message(None),
                ])),
            ])
            result = normalize_artifact(path)
            self.assertEqual(result.message_occurrences, 4)
            self.assertEqual(result.duplicate_message_occurrences, 0)
            self.assertEqual([m.message_id for m in result.messages], ["anon:0", None, "id:anon:0", None])
            self.assertEqual([m.sources[0].page_position for m in result.messages], [0, 1, 2, 3])

    def test_duplicate_retains_both_sources_and_first_canonical_message(self):
        first = message("a")
        second = copy.deepcopy(first)
        second["metadata"] = {"session_search_order": 99, "ui_flag": "new"}
        # Ordering metadata is not itself a canonical message payload.
        with tempfile.TemporaryDirectory() as directory:
            path = write_capture(pathlib.Path(directory) / "a.zip", [
                ("optional/conversation-1.bin", detail("s", [first, message(None)])),
                ("optional/conversation-2.bin", detail("s", [second, message(None)])),
            ])
            result = normalize_artifact(path)
            self.assertEqual(result.message_occurrences, 4)
            self.assertEqual(result.duplicate_message_occurrences, 1)
            self.assertEqual(len(result.messages), 3)
            item = next(m for m in result.messages if m.message_id == "a")
            self.assertIsNone(item.provider_order)
            self.assertEqual(len(item.sources), 2)
            self.assertEqual([s.member_name for s in item.sources],
                             ["optional/conversation-1.bin", "optional/conversation-2.bin"])
            self.assertNotEqual(item.sources[0].source_object_sha256, item.sources[1].source_object_sha256)

    def test_conflicting_duplicate_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_capture(pathlib.Path(directory) / "a.zip", [
                ("optional/conversation-1.bin", detail("s", [message("a", "first")])),
                ("optional/conversation-2.bin", detail("s", [message("a", "changed")])),
            ])
            with self.assertRaisesRegex(ValueError, "^conflicting duplicate message_id: a$"):
                normalize_artifact(path)
