"""Bounded accepted source normalization without changing ordinary ingest."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from session_search.artifact import ArtifactReadBudget, normalize_artifact
from session_search.corpus_store import (
    CorpusPaths,
    _normalize_accepted_entry,
    ingest_artifact,
    read_accepted_ledger,
)
from test_artifact_normalization import detail, write_capture
from test_artifact_identity_contract import message


class BoundedArtifactTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = write_capture(
            self.root / "source.zip",
            [
                (
                    "optional/conversation-1.bin",
                    detail("s", [message("a"), message(None)]),
                ),
                (
                    "optional/conversation-2.bin",
                    detail("s", [message("a"), message(None)]),
                ),
            ],
        )
        with zipfile.ZipFile(self.path) as zf:
            self.sizes = {i.filename: i.file_size for i in zf.infolist()}
        self.cost = self.sizes["manifest.json"] + 2 * sum(
            n for name, n in self.sizes.items() if name != "manifest.json"
        )

    def test_exact_parity_and_charge_repeated_reads(self):
        expected = normalize_artifact(self.path)
        budget = ArtifactReadBudget(remaining_bytes=self.cost)
        self.assertEqual(normalize_artifact(self.path, read_budget=budget), expected)
        self.assertEqual(budget.remaining_bytes, 0)
        self.assertEqual(budget.artifacts, 1)
        self.assertEqual(budget.read_bytes, self.cost)

    def test_per_artifact_admission_before_member_open(self):
        for field, value, code in (
            (
                "max_compressed_bytes",
                self.path.stat().st_size - 1,
                "ARTIFACT_COMPRESSED_BUDGET",
            ),
            ("max_members", 2, "ARTIFACT_MEMBER_COUNT"),
            (
                "max_member_bytes",
                max(self.sizes.values()) - 1,
                "ARTIFACT_MEMBER_BUDGET",
            ),
            (
                "max_uncompressed_bytes",
                sum(self.sizes.values()) - 1,
                "ARTIFACT_UNCOMPRESSED_BUDGET",
            ),
        ):
            with self.subTest(field=field):
                budget = ArtifactReadBudget(**{field: value})
                with patch.object(
                    zipfile.ZipFile,
                    "open",
                    side_effect=AssertionError("unexpected member read"),
                ):
                    with self.assertRaisesRegex(ValueError, code):
                        normalize_artifact(self.path, read_budget=budget)
                self.assertEqual(budget.read_bytes, 0)

    def test_shared_budget_rejects_before_repeat_read(self):
        budget = ArtifactReadBudget(remaining_bytes=2 * self.cost - 1)
        normalize_artifact(self.path, read_budget=budget)
        with self.assertRaisesRegex(ValueError, "ARTIFACT_READ_BUDGET"):
            normalize_artifact(self.path, read_budget=budget)
        self.assertLessEqual(budget.read_bytes, 2 * self.cost - 1)

    def test_deflated_archive_parity_and_unsupported_compression(self):
        for method in (zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2):
            target = self.root / f"method-{method}.zip"
            with (
                zipfile.ZipFile(self.path) as src,
                zipfile.ZipFile(target, "w", compression=method) as dst,
            ):
                for name in src.namelist():
                    dst.writestr(name, src.read(name))
            if method == zipfile.ZIP_DEFLATED:
                self.assertEqual(
                    normalize_artifact(target, read_budget=ArtifactReadBudget()),
                    normalize_artifact(target),
                )
            else:
                with patch.object(
                    zipfile.ZipFile,
                    "open",
                    side_effect=AssertionError("unexpected read"),
                ):
                    with self.assertRaisesRegex(
                        ValueError, "ARTIFACT_COMPRESSION_UNSUPPORTED"
                    ):
                        normalize_artifact(target, read_budget=ArtifactReadBudget())

    def test_failed_member_read_remains_charged(self):
        budget = ArtifactReadBudget()
        with zipfile.ZipFile(self.path) as zf:
            with patch.object(
                zf, "open", side_effect=OSError("synthetic read failure")
            ):
                with self.assertRaises(OSError):
                    budget.read(zf, "manifest.json")
        self.assertEqual(budget.read_bytes, self.sizes["manifest.json"])
        self.assertEqual(budget.remaining_bytes, 64 * 1024**2 - budget.read_bytes)

    def test_duplicate_zip_names_rejected_before_member_read(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(self.path, "a") as zf:
                zf.writestr("manifest.json", "{}")
        with patch.object(
            zipfile.ZipFile, "open", side_effect=AssertionError("unexpected read")
        ):
            with self.assertRaisesRegex(ValueError, "ARTIFACT_DUPLICATE_MEMBER"):
                normalize_artifact(self.path, read_budget=ArtifactReadBudget())

    def test_duplicate_manifest_entries_rejected_before_payload_read(self):
        path = self.root / "duplicate-manifest.zip"
        with zipfile.ZipFile(self.path) as src, zipfile.ZipFile(path, "w") as dst:
            manifest = json.loads(src.read("manifest.json"))
            manifest["files"].append(manifest["files"][0])
            dst.writestr("manifest.json", json.dumps(manifest))
            for name in src.namelist():
                if name != "manifest.json":
                    dst.writestr(name, src.read(name))
        real_open = zipfile.ZipFile.open

        def manifest_only(zf, name, *args, **kwargs):
            self.assertEqual(name, "manifest.json")
            return real_open(zf, name, *args, **kwargs)

        with patch.object(zipfile.ZipFile, "open", manifest_only):
            with self.assertRaisesRegex(ValueError, "ARTIFACT_MANIFEST_ROSTER"):
                normalize_artifact(path, read_budget=ArtifactReadBudget())

    def test_accepted_entry_preserves_identity_and_ledger_contract(self):
        root = self.root / "corpus"
        ingest_artifact(self.path, root)
        paths = CorpusPaths.from_root(root)
        sha, entry = next(iter(read_accepted_ledger(paths).items()))
        expected = _normalize_accepted_entry(paths, sha, entry)
        self.assertEqual(
            _normalize_accepted_entry(
                paths, sha, entry, read_budget=ArtifactReadBudget()
            ),
            expected,
        )
        with self.assertRaisesRegex(RuntimeError, "metadata mismatch"):
            _normalize_accepted_entry(
                paths,
                sha,
                dict(entry, session_id="wrong"),
                read_budget=ArtifactReadBudget(),
            )
        with self.assertRaisesRegex(ValueError, "ARTIFACT_COMPRESSED_BUDGET"):
            _normalize_accepted_entry(
                paths,
                sha,
                entry,
                read_budget=ArtifactReadBudget(max_compressed_bytes=1),
            )

    def test_invalid_budget_values(self):
        for options in (
            {"max_members": 0},
            {"max_artifacts": True},
            {"remaining_bytes": -1},
        ):
            with (
                self.subTest(options=options),
                self.assertRaisesRegex(ValueError, "ARTIFACT_BUDGET_INVALID"),
            ):
                ArtifactReadBudget(**options)

    def test_member_length_mismatch_consumes_reserved_bytes(self):
        budget = ArtifactReadBudget()
        with zipfile.ZipFile(self.path) as zf:
            with patch.object(zf, "open", return_value=io.BytesIO(b"")):
                with self.assertRaisesRegex(
                    ValueError, "ARTIFACT_MEMBER_SIZE_MISMATCH"
                ):
                    budget.read(zf, "manifest.json")
        self.assertEqual(budget.read_bytes, self.sizes["manifest.json"])

    def test_corrupt_accepted_blob_rejected_before_member_read(self):
        corpus = self.root / "corpus"
        ingest_artifact(self.path, corpus)
        paths = CorpusPaths.from_root(corpus)
        sha, entry = next(iter(read_accepted_ledger(paths).items()))
        blob = paths.artifacts_sha256 / (sha + ".zip")
        raw = blob.read_bytes()
        blob.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
        budget = ArtifactReadBudget()
        with patch.object(
            zipfile.ZipFile, "open", side_effect=AssertionError("unexpected read")
        ):
            with self.assertRaisesRegex(RuntimeError, "FAILED_INTEGRITY"):
                _normalize_accepted_entry(paths, sha, entry, read_budget=budget)
        self.assertEqual(budget.read_bytes, 0)

    def test_failed_accepted_integrity_attempt_consumes_admission(self):
        corpus = self.root / "corpus"
        ingest_artifact(self.path, corpus)
        paths = CorpusPaths.from_root(corpus)
        sha, entry = next(iter(read_accepted_ledger(paths).items()))
        blob = paths.artifacts_sha256 / (sha + ".zip")
        original = blob.read_bytes()
        blob.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        budget = ArtifactReadBudget(
            max_artifacts=1, remaining_compressed_bytes=len(original)
        )
        with self.assertRaisesRegex(RuntimeError, "FAILED_INTEGRITY"):
            _normalize_accepted_entry(paths, sha, entry, read_budget=budget)
        self.assertEqual(budget.artifacts, 1)
        self.assertEqual(budget.remaining_compressed_bytes, 0)
        self.assertEqual(budget.read_bytes, 0)
        with patch(
            "session_search.corpus_store.file_sha256",
            side_effect=AssertionError("unexpected integrity read"),
        ):
            with self.assertRaisesRegex(ValueError, "ARTIFACT_COUNT_BUDGET"):
                _normalize_accepted_entry(paths, sha, entry, read_budget=budget)

    def test_operation_count_and_compressed_work_bound(self):
        for options, code in (
            ({"max_artifacts": 1}, "ARTIFACT_COUNT_BUDGET"),
            (
                {"remaining_compressed_bytes": self.path.stat().st_size},
                "ARTIFACT_COMPRESSED_WORK_BUDGET",
            ),
        ):
            budget = ArtifactReadBudget(**options)
            normalize_artifact(self.path, read_budget=budget)
            with patch.object(
                zipfile.ZipFile, "open", side_effect=AssertionError("unexpected read")
            ):
                with self.assertRaisesRegex(ValueError, code):
                    normalize_artifact(self.path, read_budget=budget)


if __name__ == "__main__":
    unittest.main()
