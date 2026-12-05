import hashlib
import io
import json
import unittest
from urllib.error import HTTPError

from session_search.neon_text_source import NeonTextSource
from test_semantic_transport import FakeOpener, FakeResponse


GEN = "a" * 64
A = hashlib.sha256(b"alpha").hexdigest()
B = hashlib.sha256(b"beta").hexdigest()
TOKEN = "synthetic-reader-token"


def group(key, text):
    return {"text_sha": key, "text": text, "occurrences": [
        {"shard_id": "chatgpt-0003", "generation_id": GEN, "provider": "chatgpt"}
    ]}


def reply(counts, groups, truncated=False, **changes):
    return FakeResponse({
        "status": "OK", "generation_binding": "router_pinned_v1",
        "shard_id": "chatgpt-0003", "generation_id": GEN, "provider": "chatgpt",
        "counts": counts, "groups": groups, "truncated": truncated, **changes,
    })


class NeonTextSourceTest(unittest.TestCase):
    def source(self, *replies):
        opener = FakeOpener(replies)
        reader = NeonTextSource("https://source.example/text-lookup", TOKEN,
                                shard_id="chatgpt-0003", generation=GEN,
                                provider="chatgpt", opener=opener)
        return reader, opener

    def test_reads_expected_originals_and_continues_truncated_suffix(self):
        reader, opener = self.source(
            reply({A: 1, B: 1}, [group(A, "alpha")], True),
            reply({B: 1}, [group(B, "beta")]),
        )
        self.assertEqual(reader.read([A, B]), {A: "alpha", B: "beta"})
        self.assertEqual([json.loads(r.data)["text_hashes"] for r, _ in opener.calls],
                         [[A, B], [B]])
        self.assertTrue(all(r.headers["Authorization"] == "Bearer " + TOKEN
                            for r, _ in opener.calls))

    def test_missing_original_fails(self):
        reader, _ = self.source(reply({A: 0}, []))
        with self.assertRaisesRegex(ValueError, "SOURCE_MISSING"):
            reader.read([A])

    def test_rejects_stale_bad_text_partial_or_malformed_group(self):
        bad = [
            reply({A: 1}, [group(A, "alpha")], generation_id="b" * 64),
            reply({A: 1}, [group(A, "different")]),
            reply({A: 2}, [group(A, "alpha")]),
            reply({A: 1}, [], True),
            reply({A: 1}, [group(A, "alpha")], True),
        ]
        for response in bad:
            with self.subTest(response=response), self.assertRaisesRegex(ValueError, "SOURCE_"):
                self.source(response)[0].read([A])

    def test_rejects_noncanonical_input_before_request(self):
        reader, opener = self.source()
        for keys in ([], [A, A], ["not-a-hash"], [f"{i:064x}" for i in range(51)]):
            with self.assertRaises(ValueError):
                reader.read(keys)
        self.assertEqual(opener.calls, [])

    def test_http_failure_does_not_expose_secret_or_body(self):
        error = HTTPError("https://source.example/text-lookup", 401,
                          "unauthorized", {}, io.BytesIO(TOKEN.encode()))
        reader, _ = self.source(error)
        with self.assertRaisesRegex(RuntimeError, "^SOURCE_HTTP_401$"):
            reader.read([A])
