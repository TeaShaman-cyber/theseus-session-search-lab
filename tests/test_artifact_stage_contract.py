"""Synthetic whole-artifact contract tests, independent of normalization stages."""
import hashlib
import itertools
import json
import pathlib
import tempfile
import unittest
import zipfile

from session_search.artifact import normalize_artifact
from test_artifact_normalization import detail, write_capture
from test_artifact_identity_contract import message


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def child(path, messages, **overrides):
    payload = detail("s", messages)
    payload.update(chatgpt_source_conversation_id="original",
                   chatgpt_selected_leaf_id="leaf", chatgpt_branch_count=1,
                   chatgpt_selected_is_current=True, chatgpt_snapshot_scope="full")
    manifest = dict(schema="theseus.session-search.chatgpt-export-child.v1",
                    source_adapter="chatgpt-export", session_id="s",
                    source_conversation_id="original", branch_leaf_id="leaf",
                    branch_count=1, selected_is_current=True, snapshot_scope="full")
    manifest.update(overrides)
    name = "optional/conversation-1.bin"
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    manifest["files"] = [dict(name=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())]
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr(name, data)
    return path


def projected(parts, source=None):
    item = message("m")
    item["content"]["parts"] = parts
    item["metadata"] = dict(chatgpt_projection="multimodal-text",
                            chatgpt_source_role="user",
                            chatgpt_source_content_type="multimodal_text")
    if source is not None:
        item["metadata"]["chatgpt_projection_source_content"] = source
    return item


def trace(source):
    return dict(id="trace", author={"role": "user"},
                content={"content_type": "unknown", "source_content": source},
                metadata=dict(chatgpt_projection="multimodal-trace",
                              chatgpt_source_message_id="m", chatgpt_source_role="user"))


class ArtifactStageContract(unittest.TestCase):
    def test_page_and_message_orders_are_independent(self):
        # Page chronology follows time; storage provenance follows capture order.
        with tempfile.TemporaryDirectory() as td:
            for order in itertools.permutations(range(3)):
                pages = []
                messages = [
                    dict(message("a"), create_time=30, metadata={"session_search_order": 0}),
                    dict(message("b"), create_time=10, metadata={"session_search_order": False}),
                    message("c"),
                ]
                for i in order:
                    page = detail("s", [messages[i]], title=str(i))
                    page["page_info"] = dict(has_previous_page=i == 1, has_next_page=i == 2,
                                             start_cursor=str(i), end_cursor=str(i+1))
                    pages.append((f"optional/conversation-{i}.bin", page))
                result = normalize_artifact(write_capture(pathlib.Path(td)/"a.zip", pages))
                self.assertEqual(result.title, str(order[0]))
                self.assertEqual(result.coverage_state, "PARTIAL_SESSION_SLICE")
                self.assertTrue(result.has_previous_page)
                self.assertTrue(result.has_next_page)
                self.assertEqual([p.member_name for p in result.pages], [p[0] for p in pages])
                self.assertEqual([m.message_id for m in result.messages], ["a","b","c"])
                self.assertEqual([m.provider_order for m in result.messages], [0,None,None])
                for i, m in enumerate(result.messages):
                    self.assertEqual(m.sources[0].capture_sequence, order.index(i))
                    self.assertEqual(m.sources[0].source_object_sha256, digest(messages[i]))

    def test_multimodal_lineage_routes_and_exact_digest(self):
        source = {"content_type": "multimodal_text", "parts": ["текст"]}
        rich = {"content_type": "multimodal_text", "parts": ["текст",
                {"content_type": "audio_transcription", "text": "audio"},
                {"content_type": "image_asset_pointer", "asset_pointer": "synthetic"}]}
        with tempfile.TemporaryDirectory() as td:
            for content, parts, use_trace, use_embedded in [
                (source, ["текст"], False, False),
                (source, ["текст"], False, True),
                (rich, ["текст","audio"], True, False),
                (rich, ["текст","audio"], True, True),
                (rich, ["текст","audio"], False, True),
            ]:
                p = projected(parts, content if use_embedded else None)
                items = [p, trace(content)] if use_trace else [p]
                result = normalize_artifact(child(pathlib.Path(td)/"a.zip", items))
                m = next(m for m in result.messages if m.message_id == "m")
                expected = digest(dict(version="session-search-message-v1", author_role="user",
                                       content_type="multimodal_text", content=content))
                self.assertEqual(m.projection_source_canonical_sha256, expected)
                self.assertEqual(m.text, "\n".join(parts))
                self.assertEqual(result.source_conversation_id, "original")
                self.assertEqual(result.branch_count, 1)

    def test_validation_precedence_and_exact_failures(self):
        source = {"content_type":"multimodal_text","parts":["x"]}
        malformed = trace(source)
        malformed["metadata"]["chatgpt_source_message_id"] = ""
        conflicting = trace(dict(source, extra="different"))
        invalid_lineage = projected(["x"])
        invalid_lineage["metadata"]["chatgpt_source_content_type"] = "text"
        malformed_embedded = projected(["x"], [])
        mismatch = projected(["not x"], source)
        wrong_role = projected(["x"], source)
        wrong_role["author"]["role"] = "assistant"
        missing_id = projected(["x"])
        missing_id["id"] = None
        bad_parts = projected([True])
        conflicts = [message("d", "first"), message("d", "second")]
        cases = [
            ([missing_id, malformed], "malformed multimodal projection trace"),
            ([trace(source), conflicting, missing_id], "conflicting multimodal projection trace"),
            ([missing_id], "projected multimodal message id missing"),
            ([invalid_lineage], "multimodal projection lineage missing"),
            ([malformed_embedded], "multimodal projection lineage malformed"),
            ([projected(["x"], dict(source, extra="different")), trace(source)],
             "conflicting multimodal projection lineage"),
            ([bad_parts], "multimodal projection lineage missing"),
            ([mismatch], "multimodal projection payload mismatch"),
            ([wrong_role], "multimodal projection payload mismatch"),
            ([*conflicts, mismatch], "multimodal projection payload mismatch"),
            ([*conflicts], "conflicting duplicate message_id: d"),
        ]
        with tempfile.TemporaryDirectory() as td:
            for items, expected in cases:
                with self.subTest(expected=expected):
                    with self.assertRaisesRegex(ValueError, expected + "$"):
                        normalize_artifact(child(pathlib.Path(td)/"a.zip", items))
            with self.assertRaisesRegex(ValueError, "branch provenance mismatch: session_id$"):
                normalize_artifact(child(pathlib.Path(td)/"a.zip", [malformed], session_id="other"))
