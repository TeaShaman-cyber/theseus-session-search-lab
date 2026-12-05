"""Content-addressed publication of already qualified private generation artifacts."""

import copy
import json
import unittest
from unittest.mock import patch

from session_search.maxsim_binding import publish_binding
from session_search.semantic_generation import _digest
from session_search.semantic_transport import QdrantHTTPTransport
import test_maxsim_http as fixtures
from test_semantic_transport import FakeOpener, FakeResponse


class BindingPublishTest(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.CandidateHttpTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture.fixture
        self.binding = {
            "manifest": fixture.manifest, "ready": fixture.ready,
            "roster": fixture.roster,
        }
        self.path = self.fixture.root / "binding.json"
        self.metadata = {"unrelated": {"version": 1}}
        self.writes = []
        self.original = self.fixture.index.transport
        self.fixture.index.transport = self.transport

    def transport(self, method, path, body):
        if method == "PATCH":
            assert path == ""
            self.writes.append(copy.deepcopy(body))
            self.metadata.update(copy.deepcopy(body["metadata"]))
            return True
        result = self.original(method, path, body)
        if method == "GET" and path == "":
            result["config"]["metadata"] = copy.deepcopy(self.metadata)
        return result

    def publish(self, binding=None):
        self.path.write_text(json.dumps(self.binding if binding is None else binding))
        self.path.chmod(0o600)
        return publish_binding(self.fixture.corpus, self.fixture.receipts,
                               self.fixture.index, self.path)

    def test_publish_then_exact_replay_preserves_points_and_other_metadata(self):
        before = copy.deepcopy(self.fixture.transport.points)
        pin = _digest(self.binding)
        result = self.publish()
        self.assertEqual(result["status"], "PUBLISHED")
        self.assertTrue(result["created"])
        self.assertEqual(result["binding_sha256"], pin)
        self.assertEqual(self.metadata["theseus_binding_" + pin], self.binding)
        self.assertEqual(self.metadata["unrelated"], {"version": 1})
        self.assertEqual(self.fixture.transport.points, before)
        self.assertFalse(self.publish()["created"])
        self.assertEqual(len(self.writes), 1)

    def test_conflicting_existing_binding_is_never_overwritten(self):
        self.metadata["theseus_binding_" + _digest(self.binding)] = {"conflict": True}
        before = copy.deepcopy(self.metadata)
        with self.assertRaisesRegex(ValueError, "BINDING_CONFLICT"):
            self.publish()
        self.assertEqual(self.metadata, before)
        self.assertFalse(self.writes)

    def test_source_change_and_missing_membership_refuse_publication(self):
        points = copy.deepcopy(self.fixture.transport.points)
        self.fixture.transport.points.clear()
        with self.assertRaises(ValueError):
            self.publish()
        self.fixture.transport.points.update(points)
        self.fixture.ingest("changed", ["300"])
        with self.assertRaises(ValueError):
            self.publish()
        self.assertFalse(self.writes)

    def test_wrong_roster_digest_or_extra_locator_fields_refused(self):
        wrong = copy.deepcopy(self.binding)
        wrong["roster"]["roster_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.publish(wrong)
        wrong = copy.deepcopy(self.binding)
        roster = wrong["roster"]
        next(iter(roster["by_text_sha"].values()))[0]["extra"] = "unapproved"
        roster["roster_sha256"] = _digest({k: v for k, v in roster.items() if k != "roster_sha256"})
        with self.assertRaisesRegex(ValueError, "BINDING_LOCATOR"):
            self.publish(wrong)
        self.assertFalse(self.writes)

    def test_capacity_refuses_without_pruning(self):
        with patch("session_search.maxsim_binding.MAX_BINDING_BYTES", 1):
            with self.assertRaisesRegex(ValueError, "BINDING_LIMIT"):
                self.publish()
        self.metadata["other"] = "x" * 3_000_000
        with self.assertRaisesRegex(ValueError, "BINDING_COLLECTION_LIMIT"):
            self.publish()
        self.assertFalse(self.writes)
        self.assertIn("other", self.metadata)

    def test_readback_required(self):
        def dropped(method, path, body):
            if method == "PATCH":
                return True
            return self.transport(method, path, body)
        self.fixture.index.transport = dropped
        with self.assertRaisesRegex(ValueError, "BINDING_READBACK"):
            self.publish()


class MetadataTransportTest(unittest.TestCase):
    def test_only_one_content_addressed_binding_can_be_patched(self):
        value = {"manifest": {}, "ready": {}, "roster": {}}
        body = {"metadata": {"theseus_binding_" + _digest(value): value}}
        opener = FakeOpener([FakeResponse({"status": "ok", "result": True})])
        transport = QdrantHTTPTransport("https://qdrant.example/collections/demo", opener=opener)
        self.assertTrue(transport("PATCH", "", body))
        self.assertEqual(json.loads(opener.calls[0][0].data), body)
        for path, invalid in (
            ("/points", body),
            ("", {"params": {"replication_factor": 2}}),
            ("", {"metadata": {"unrelated": value}}),
            ("", {"metadata": {"theseus_binding_" + "a" * 64: value}}),
            ("", {"metadata": {"theseus_binding_" + _digest(value): None}}),
            ("", {"metadata": {**body["metadata"], "other": value}}),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                transport("PATCH", path, invalid)
        self.assertEqual(len(opener.calls), 1)
