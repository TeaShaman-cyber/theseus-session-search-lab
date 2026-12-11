"""Bounded immutable metadata transport, using the existing SQL wire format."""
import hashlib
import json
import unittest
from unittest.mock import patch

from session_search.maxsim_neon_metadata import NeonMetadata, canonical_body
from test_semantic_transport import FakeOpener, FakeResponse


GEN = "a" * 64
TOKEN = "b" * 32
NAME = f"maxsim-stage-{GEN}-0.json"
URI = "postgresql://session_search_semantic_worker:synthetic-password@ep-test.c-7.us-east-2.aws.neon.tech/feedback_test?sslmode=require"


def response(value):
    return FakeResponse({"results": [{"fields": [{"name": "result"}], "rows": [[json.dumps(value)]]}]})


def row(doc):
    body = canonical_body(doc)
    return {"body": body, "digest": hashlib.sha256(body.encode()).hexdigest()}


class NeonMetadataTest(unittest.TestCase):
    def store(self, *values):
        opener = FakeOpener([response(v) for v in values])
        return NeonMetadata(URI, "feedback_test", opener=opener), opener

    def test_exact_bounded_read_and_missing(self):
        doc = {"generation": GEN}
        data = row(doc)
        body, digest = data["body"], data["digest"]
        pages = [{"size": len(body), "digest": digest, "chunk": body[i:i+17]}
                 for i in range(0, len(body), 17)]
        store, opener = self.store(*pages, None)
        with patch("session_search.maxsim_neon_metadata.CHUNK", 17):
            self.assertEqual(store.read(NAME), doc)
            self.assertIsNone(store.read(NAME))
        params = [json.loads(r.data)["queries"][0]["params"] for r, _ in opener.calls]
        self.assertEqual(params[:-1], [[NAME, str(i+1)] for i in range(0, len(body), 17)])
        self.assertTrue(all(r.headers["Neon-batch-read-only"] == "true" for r, _ in opener.calls))

    def test_changed_chunk_and_digest_fail_closed(self):
        doc = {"a": "x" * 25}
        data = row(doc)
        body, digest = data["body"], data["digest"]
        values = [{"size": len(body), "digest": digest, "chunk": body[:16]},
                  {"size": len(body), "digest": "0"*64, "chunk": body[16:32]}]
        store, _ = self.store(*values)
        with patch("session_search.maxsim_neon_metadata.CHUNK", 16):
            with self.assertRaisesRegex(ValueError, "CLOUD_METADATA_CHANGED"):
                store.read(NAME)
        store, _ = self.store({"size": len(body), "digest": "0"*64, "chunk": body})
        with self.assertRaisesRegex(ValueError, "CLOUD_METADATA_DIGEST"):
            store.read(NAME)

    def test_claim_append_release_use_fixed_parameters_and_do_not_publish_ready(self):
        store, opener = self.store(True, True, False, True)
        self.assertTrue(store.claim(GEN, TOKEN))
        store.append(TOKEN, NAME, {"x": 1})
        with self.assertRaisesRegex(ValueError, "CLOUD_METADATA_CONFLICT"):
            store.append(TOKEN, NAME, {"x": 2})
        with self.assertRaisesRegex(ValueError, "CLOUD_METADATA_OUTPUT"):
            store.append(TOKEN, f"maxsim-ready-{GEN}.json", {"x": 1})
        self.assertTrue(store.release(TOKEN))
        queries = [json.loads(r.data)["queries"][0] for r, _ in opener.calls]
        self.assertEqual(queries[1]["params"], [TOKEN, NAME, '{"x":1}'])
        self.assertTrue(all(r.headers["Neon-batch-read-only"] == "false" for r, _ in opener.calls))

    def test_checkpoint_pagination_and_duplicate_rejected(self):
        one = {"name": NAME, **row({"x": 1})}
        two = {"name": f"maxsim-stage-{GEN}-64.json", **row({"x": 2})}
        store, opener = self.store([one], [two], [])
        with patch("session_search.maxsim_neon_metadata.PAGE", 1):
            self.assertEqual(store.checkpoints(GEN), {one["name"]: {"x": 1}, two["name"]: {"x": 2}})
        self.assertEqual(json.loads(opener.calls[1][0].data)["queries"][0]["params"][1], NAME)
        store, _ = self.store([one], [one])
        with patch("session_search.maxsim_neon_metadata.PAGE", 1):
            with self.assertRaisesRegex(ValueError, "CLOUD_CHECKPOINT_ROSTER"):
                store.checkpoints(GEN)

    def test_wrong_role_database_and_path_rejected(self):
        for connection in (URI.replace("session_search_semantic_worker", "session_search_serving"),
                           URI.replace("feedback_test", "neondb"),
                           URI.replace(".neon.tech", ".invalid")):
            with self.assertRaises(ValueError):
                NeonMetadata(connection, "feedback_test")
        store, opener = self.store()
        with self.assertRaisesRegex(ValueError, "CLOUD_METADATA_NAME"):
            store.read("../private")
        self.assertEqual(opener.calls, [])
