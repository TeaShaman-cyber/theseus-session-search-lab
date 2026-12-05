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
URI = "postgresql://session_search_serving:synthetic-password@ep-test.c-7.us-east-2.aws.neon.tech/neondb?sslmode=require"


def group(key, text):
    return {"text_sha": key, "text": text, "occurrences": [
        {"shard_id": "chatgpt-0003", "generation_id": GEN, "provider": "chatgpt"}
    ]}


def reply(counts, groups, truncated=False, **changes):
    result = {
        "status": "OK",
        "shard_id": "chatgpt-0003", "generation_id": GEN, "provider": "chatgpt",
        "counts": counts, "groups": groups, "truncated": truncated, **changes,
    }
    return FakeResponse({"results": [{"fields": [{"name": "result"}], "rows": [[json.dumps(result)]]}]})


class NeonTextSourceTest(unittest.TestCase):
    def source(self, *replies):
        opener = FakeOpener(replies)
        reader = NeonTextSource(URI,
                                shard_id="chatgpt-0003", generation=GEN,
                                provider="chatgpt", opener=opener)
        return reader, opener

    def test_reads_expected_originals_and_continues_truncated_suffix(self):
        reader, opener = self.source(
            reply({A: 1, B: 1}, [group(A, "alpha")], True),
            reply({B: 1}, [group(B, "beta")]),
        )
        self.assertEqual(reader.read([A, B]), {A: "alpha", B: "beta"})
        requests = [r for r, _ in opener.calls]
        self.assertEqual([json.loads(r.data)["queries"][0]["params"] for r in requests],
                         [[GEN, "{" + A + "," + B + "}", "256"], [GEN, "{" + B + "}", "256"]])
        for r in requests:
            self.assertEqual(r.full_url, "https://api.c-7.us-east-2.aws.neon.tech/sql")
            self.assertEqual(r.headers["Neon-connection-string"], URI)
            self.assertEqual(r.headers["Neon-batch-read-only"], "true")
            self.assertEqual(json.loads(r.data)["queries"][0]["query"],
                             "SELECT session_search.lookup_generation_texts_v1($1,$2::text[],$3) AS result")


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
                          "unauthorized", {}, io.BytesIO(URI.encode()))
        reader, _ = self.source(error)
        with self.assertRaisesRegex(RuntimeError, "^SOURCE_HTTP_401$"):
            reader.read([A])

    def test_rejects_nonserving_or_non_neon_connection(self):
        for uri in (URI.replace("session_search_serving", "neondb_owner"),
                    URI.replace(".neon.tech", ".example.com"),
                    URI.replace(":synthetic-password", ""),
                    URI + "\n", URI + "#fragment"):
            with self.assertRaisesRegex(ValueError, "^SOURCE_CONNECTION$"):
                NeonTextSource(uri, shard_id="chatgpt-0003", generation=GEN,
                               provider="chatgpt")

    def test_malformed_sql_response_is_rejected(self):
        for body in ({"results": []}, {"results": [{"fields": [{"name": "wrong"}], "rows": [["{}"]]}]},
                     {"results": [{"fields": [{"name": "result"}], "rows": [["not json"]]}]}):
            reader, _ = self.source(FakeResponse(body))
            with self.assertRaisesRegex((RuntimeError, ValueError), "SOURCE_SQL_RESPONSE"):
                reader.read([A])
