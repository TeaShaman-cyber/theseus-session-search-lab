"""One logical reader endpoint, with explicit immutable source bindings."""
import hashlib
import json
import unittest

from session_search.router_text_source import RouterTextSource
from test_semantic_transport import FakeOpener, FakeResponse


PLAN = "a" * 64
GEN = "b" * 64
KEY = hashlib.sha256(b"synthetic").hexdigest()
URL = "https://router.example/index-source"
TOKEN = "synthetic-index-worker-token"


def reply(source_provider, **changes):
    pin = dict(shard_id=source_provider + "-0001", provider=source_provider, generation_id=GEN)
    return FakeResponse(dict(status="OK", **pin, plan_sha256=PLAN,
        counts={KEY: 1}, groups=[dict(text_sha=KEY, text="synthetic", occurrences=[pin])],
        truncated=False) | changes)


class RouterTextSourceTest(unittest.TestCase):
    def source(self, provider, *replies):
        opener = FakeOpener(replies)
        reader = RouterTextSource(URL, TOKEN, plan_sha=PLAN,
                                  shard_id=provider + "-0001",
                                  generation=GEN, provider=provider, opener=opener)
        return reader, opener

    def test_same_transport_for_multiple_and_future_providers(self):
        for provider in ("chatgpt", "deepseek", "gemini", "xai", "future"):
            with self.subTest(provider=provider):
                reader, opener = self.source(provider, reply(provider))
                self.assertEqual(reader.read([KEY]), {KEY: "synthetic"})
                req = opener.calls[0][0]
                self.assertEqual(req.full_url, URL)
                self.assertEqual(req.headers["Authorization"], "Bearer " + TOKEN)
                self.assertEqual(json.loads(req.data), {
                    "plan_sha256": PLAN, "shard_id": provider + "-0001",
                    "generation_id": GEN, "provider": provider,
                    "text_hashes": [KEY],
                })

    def test_mismatched_plan_or_pin_fails_closed(self):
        for changes in ({"plan_sha256": "c" * 64}, {"generation_id": "c" * 64},
                        {"provider": "other"}):
            with self.subTest(changes=changes):
                reader, _ = self.source("gemini", reply("gemini", **changes))
                with self.assertRaisesRegex(ValueError, "SOURCE_"):
                    reader.read([KEY])

    def test_no_arbitrary_endpoint_path_or_userinfo(self):
        for url in ("http://router.example/index-source",
                    "https://user:pass@router.example/index-source",
                    "https://router.example/search",
                    URL + "?target=other"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                RouterTextSource(url, TOKEN, plan_sha=PLAN,
                                 shard_id="gemini-0001", generation=GEN, provider="gemini")
