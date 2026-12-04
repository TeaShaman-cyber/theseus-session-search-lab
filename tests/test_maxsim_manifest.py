"""Trusted encoded roster persistence, independent of provider data."""

import copy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from session_search.corpus_store import ingest_artifact
from session_search.maxsim_matrix import DocumentSpec, MatrixIdentity
from session_search.semantic_generation import capture_generation
from session_search.maxsim_manifest import (
    create_manifest,
    read_manifest,
    publish_manifest,
    validate_manifest,
)
from test_corpus_store import _message, _write_capture


class ManifestTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.corpus = self.root / "corpus"
        self.directory = self.root / "receipts"
        self.ingest("one", ["alpha", "beta", "alpha"])
        self.plan = capture_generation(self.corpus)
        self.identities = {
            key: MatrixIdentity(
                DocumentSpec(key, 1), hashlib.sha256(key.encode()).hexdigest()
            )
            for key in self.plan.keys
        }

    def ingest(self, name, texts):
        ingest_artifact(
            _write_capture(
                self.root / (name + ".zip"),
                name,
                [_message(str(i), t, float(i + 1)) for i, t in enumerate(texts)],
            ),
            self.corpus,
        )

    def test_roundtrip_and_idempotent_publish(self):
        doc = create_manifest(self.plan, self.identities)
        self.assertEqual(doc["status"], "ENCODED_ROSTER")
        self.assertNotEqual(doc["generation"], self.plan.generation)
        self.assertEqual(validate_manifest(self.plan, doc), self.identities)
        self.assertTrue(publish_manifest(self.directory, self.corpus, self.plan, doc))
        self.assertFalse(publish_manifest(self.directory, self.corpus, self.plan, doc))
        self.assertEqual(
            read_manifest(self.directory, self.corpus, self.plan), self.identities
        )
        files = list(self.directory.glob("maxsim-encoded-*.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
        self.assertNotIn("alpha", files[0].read_text())
        self.assertNotIn("beta", files[0].read_text())

    def test_missing_extra_or_substituted_identity(self):
        for bad in (
            {},
            {**self.identities, "0" * 64: next(iter(self.identities.values()))},
            dict(
                zip(
                    self.plan.keys,
                    reversed(list(self.identities.values())),
                    strict=True,
                )
            ),
        ):
            with self.assertRaises(ValueError):
                create_manifest(self.plan, bad)

    def test_saved_roster_checks_source_and_generation(self):
        from session_search.maxsim_manifest import validate_saved_manifest
        from session_search.semantic_generation import _digest

        doc = create_manifest(self.plan, self.identities)
        self.assertEqual(
            validate_saved_manifest(doc, doc["generation"]), self.identities
        )
        for field in ("content_sha256", "occurrence_sha256", "accepted_set_sha256"):
            changed = copy.deepcopy(doc)
            changed["source"][field] = "0" * 64
            changed["manifest_sha"] = _digest(
                {k: v for k, v in changed.items() if k != "manifest_sha"}
            )
            with self.assertRaises(ValueError):
                validate_saved_manifest(changed, doc["generation"])
        with self.assertRaises(ValueError):
            validate_saved_manifest(doc, "0" * 64)

    def test_saved_source_generation_independent_of_outer_digest(self):
        from session_search.maxsim_manifest import (
            _generation_id,
            validate_saved_manifest,
        )
        from session_search.semantic_generation import _digest

        doc = create_manifest(self.plan, self.identities)
        changed = copy.deepcopy(doc)
        changed["source"]["generation"] = "0" * 64
        changed["generation"] = _generation_id(changed["source"])
        changed["manifest_sha"] = _digest(
            {k: v for k, v in changed.items() if k != "manifest_sha"}
        )
        with self.assertRaisesRegex(ValueError, "MANIFEST_GENERATION"):
            validate_saved_manifest(changed, changed["generation"])

    def test_mutated_manifest_refused(self):
        doc = create_manifest(self.plan, self.identities)
        for field, value in (
            ("status", "READY"),
            ("generation", "0" * 64),
            ("recipe", "other"),
            ("source", {}),
            ("rows", []),
        ):
            changed = copy.deepcopy(doc)
            changed[field] = value
            with self.assertRaises(ValueError):
                validate_manifest(self.plan, changed)
        changed = copy.deepcopy(doc)
        changed["rows"][0]["matrix_sha"] = "0" * 64
        with self.assertRaises(ValueError):
            validate_manifest(self.plan, changed)

    def test_conflict_never_overwrites(self):
        doc = create_manifest(self.plan, self.identities)
        publish_manifest(self.directory, self.corpus, self.plan, doc)
        changed = dict(self.identities)
        key = self.plan.keys[0]
        changed[key] = MatrixIdentity(changed[key].spec, "0" * 64)
        with self.assertRaisesRegex(ValueError, "SEMANTIC_RECEIPT_CONFLICT"):
            publish_manifest(
                self.directory,
                self.corpus,
                self.plan,
                create_manifest(self.plan, changed),
            )
        self.assertEqual(
            read_manifest(self.directory, self.corpus, self.plan), self.identities
        )

    def test_stale_source_not_current(self):
        doc = create_manifest(self.plan, self.identities)
        publish_manifest(self.directory, self.corpus, self.plan, doc)
        self.ingest("two", ["alpha"])
        current = capture_generation(self.corpus)
        self.assertNotEqual(current.generation, self.plan.generation)
        with self.assertRaises(ValueError):
            validate_manifest(current, doc)
        with self.assertRaises(ValueError):
            read_manifest(self.directory, self.corpus, current)

    def test_stale_plan_cannot_publish(self):
        doc = create_manifest(self.plan, self.identities)
        self.ingest("two", ["gamma"])
        with self.assertRaisesRegex(ValueError, "SOURCE_CHANGED"):
            publish_manifest(self.directory, self.corpus, self.plan, doc)
        self.assertEqual(list(self.directory.glob("maxsim-encoded-*.json")), [])

    def test_write_budget_checked_before_publication(self):
        doc = create_manifest(self.plan, self.identities)
        with patch("session_search.maxsim_manifest.MAX_BYTES", 1):
            with self.assertRaisesRegex(ValueError, "MANIFEST_FILE_BUDGET"):
                publish_manifest(self.directory, self.corpus, self.plan, doc)
        self.assertEqual(list(self.directory.glob("maxsim-encoded-*.json")), [])

    def test_read_budget_exact_boundary(self):
        doc = create_manifest(self.plan, self.identities)
        publish_manifest(self.directory, self.corpus, self.plan, doc)
        size = next(self.directory.glob("maxsim-encoded-*.json")).stat().st_size
        with patch("session_search.maxsim_manifest.MAX_BYTES", size):
            self.assertEqual(
                read_manifest(self.directory, self.corpus, self.plan), self.identities
            )
        with patch("session_search.maxsim_manifest.MAX_BYTES", size - 1):
            with self.assertRaisesRegex(ValueError, "MANIFEST_FILE_BUDGET"):
                read_manifest(self.directory, self.corpus, self.plan)

    def test_reject_unsafe_file_and_directory(self):
        doc = create_manifest(self.plan, self.identities)
        with self.assertRaises(ValueError):
            publish_manifest(self.corpus / "receipts", self.corpus, self.plan, doc)
        publish_manifest(self.directory, self.corpus, self.plan, doc)
        path = next(self.directory.glob("maxsim-encoded-*.json"))
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            read_manifest(self.directory, self.corpus, self.plan)
        path.chmod(0o600)
        path.write_text('{"schema":"x","schema":"y"}')
        with self.assertRaises(ValueError):
            read_manifest(self.directory, self.corpus, self.plan)


if __name__ == "__main__":
    unittest.main()
