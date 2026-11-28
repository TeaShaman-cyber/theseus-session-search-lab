"""Fail-closed boundaries for local configuration and synthetic review receipts."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts.alternative_review_status import classify_alternative_review
from session_search.reconciliation import load_concept_registry
import test_alternative_review_status as review_fixture


class ConceptRegistryMatrix(unittest.TestCase):
    def test_registry_shape_and_normalization(self):
        schema = "theseus.session-search-controlled-concepts.v0"
        good = {"id": " alpha ", "preferred_label": " Café ", "aliases": [" RAG ", "Café-au-lait"]}
        def envelope(*concepts):
            return {"schema": schema, "concepts": list(concepts)}
        cases = [
            (None, "CONCEPT_REGISTRY_SCHEMA_UNSUPPORTED"),
            ({"schema": "other"}, "CONCEPT_REGISTRY_SCHEMA_UNSUPPORTED"),
            ({"schema": schema, "concepts": {}}, "CONCEPT_REGISTRY_INVALID"),
            (envelope(None), "CONCEPT_INVALID"),
            (envelope({**good, "id": 1}), "CONCEPT_ID_INVALID"),
            (envelope({**good, "id": " "}), "CONCEPT_ID_INVALID"),
            (envelope(good, {**good, "id": "alpha"}), "CONCEPT_ID_INVALID"),
            (envelope({**good, "preferred_label": None}), "CONCEPT_LABEL_INVALID"),
            (envelope({**good, "preferred_label": " "}), "CONCEPT_LABEL_INVALID"),
            (envelope({**good, "aliases": "RAG"}), "CONCEPT_ALIASES_INVALID"),
            (envelope({**good, "aliases": [1]}), "CONCEPT_ALIASES_INVALID"),
            (envelope({**good, "aliases": [" "]}), "CONCEPT_ALIASES_INVALID"),
            (envelope({**good, "preferred_label": "..."}), "CONCEPT_FORM_UNSEARCHABLE"),
            (envelope({**good, "aliases": ["___"]}), "CONCEPT_FORM_UNSEARCHABLE"),
            (envelope(good, {**good, "id": "alpha", "preferred_label": None}), "CONCEPT_ID_INVALID"),
        ]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "registry.json"
            for raw, error in cases:
                with self.subTest(raw=raw):
                    path.write_text(json.dumps(raw), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "^" + error + "$"):
                        load_concept_registry(path)
            path.write_text(json.dumps(envelope(good)), encoding="utf-8")
            self.assertEqual(load_concept_registry(str(path)), {"schema": schema, "concepts": [{
                "id": "alpha", "preferred_label": "Café", "aliases": ["RAG", "Café-au-lait"],
                "forms": ["Café", "RAG", "Café-au-lait"], "normalized_forms": ["cafe", "rag", "cafe au lait"],
            }]})
            path.write_text(json.dumps(envelope({**good, "aliases": []})), encoding="utf-8")
            self.assertEqual(load_concept_registry(path)["concepts"][0]["normalized_forms"], ["cafe"])

    def test_unreadable_registry_never_becomes_empty_registry(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "registry.json"
            with self.assertRaisesRegex(ValueError, "^CONCEPT_REGISTRY_UNREADABLE:"):
                load_concept_registry(path)
            for raw in (b"not-json", b"\xff"):
                path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "^CONCEPT_REGISTRY_UNREADABLE:"):
                    load_concept_registry(path)


class ReviewReceiptBoundaryMatrix(unittest.TestCase):
    def test_invalid_attestation_never_revives_older_clean(self):
        head = review_fixture.HEAD
        older = review_fixture.receipt()
        newer = review_fixture.receipt(updated_at="2026-11-22T04:00:00Z")
        payload = json.loads(newer["body"].removeprefix("<!-- alternative-review-state:v1 ").removesuffix(" -->"))
        a, b = payload["reviewers"]
        cases = [
            ({"head_sha": "A"*40}, "head-sha-invalid"),
            ({"head_sha": None, "status": "bad"}, "head-sha-invalid"),
            ({"status": "pending"}, "receipt-status-invalid"),
            ({"status": "FINDINGS"}, "receipt-status-reviewer-mismatch"),
            ({"status": None, "reviewed_at": None}, "receipt-status-invalid"),
            ({"reviewed_at": "2026-11-22T04:00:00"}, "reviewed-at-invalid"),
            ({"reviewed_at": ""}, "reviewed-at-invalid"),
            ({"operator_version": "x"*65}, "operator-version-invalid"),
            ({"reviewers": {}}, "reviewers-invalid"),
            ({"reviewers": []}, "reviewers-invalid"),
            ({"reviewers": [a, None]}, "reviewer-invalid"),
            ({"reviewers": [{**a, "provider_route": " "}, b]}, "reviewer-identity-invalid"),
            ({"reviewers": [{**a, "model": ""}, b]}, "reviewer-identity-invalid"),
            ({"reviewers": [{**a, "verdict": "pending"}, b]}, "reviewer-verdict-invalid"),
            ({"reviewers": [{**a, "result_sha256": "B"*64}, b]}, "review-result-sha256-invalid"),
            ({"reviewers": [{**a, "result_sha256": "b"*63}, b]}, "review-result-sha256-invalid"),
            ({"reviewers": [a, {**a, "provider_route": " "+a["provider_route"]+" ", "model": " "+a["model"]+" "}]}, "insufficient-distinct-reviewers"),
            ({"reviewers": [{**a, "verdict": "bad", "result_sha256": None}, b]}, "reviewer-verdict-invalid"),
        ]
        for change, reason in cases:
            with self.subTest(reason=reason, change=change):
                comment = {**newer, "body": "<!-- alternative-review-state:v1 " + json.dumps({**payload, **change}) + " -->"}
                for comments in ([older, comment], [comment, older]):
                    self.assertEqual(classify_alternative_review(comments, head), {
                        "status": "INVALID", "reason": reason, "head_sha": head,
                        "reviewed_commit": None, "reviewer_count": 0, "fallback": True,
                    })
        findings = {**newer, "body": "<!-- alternative-review-state:v1 " + json.dumps({**payload, "reviewers": [{**a, "verdict": "FINDINGS"}]}) + " -->"}
        self.assertEqual(classify_alternative_review([older, findings], head)["status"], "FINDINGS")
        stale = {**newer, "body": "<!-- alternative-review-state:v1 " + json.dumps({**payload, "head_sha": "d"*40, "status": "bad"}) + " -->"}
        self.assertEqual(classify_alternative_review([older, stale], head)["status"], "STALE")
