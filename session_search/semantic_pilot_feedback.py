"""Audit supplied semantic request/feedback evidence without exposing identifiers."""

from collections import Counter, defaultdict

from .retrieval_experience import (
    PILOT_OPERATOR,
    PILOT_USEFULNESS,
    _require_request_ref,
    validate_feedback_record,
)


def audit_completion(eligible_refs, records):
    """Count against an independently supplied, unique eligible request roster.

    This is not a live request ledger or delivery guarantee. Records must be
    collected from the intended store with independent readback. The caller
    owns cohort/time-window completeness; no raw request refs leave the audit.
    """
    eligible = set()
    for ref in eligible_refs:
        ref = _require_request_ref(ref, "PILOT_REQUEST_REF_INVALID")
        if ref in eligible:
            raise ValueError("PILOT_DUPLICATE_REQUEST")
        eligible.add(ref)
    seen = set()
    by_request = defaultdict(set)
    outside = set()
    duplicates = ignored = 0
    for raw in records:
        record = validate_feedback_record(raw)
        feedback = record["feedback"]
        if feedback["operator"]["name"] != PILOT_OPERATOR:
            ignored += 1
            continue
        identity = record["feedback_ref"]
        if identity in seen:
            duplicates += 1
            continue
        seen.add(identity)
        ref = feedback["baseline_request_ref"]
        if ref not in eligible:
            outside.add(ref)
            continue
        by_request[ref].add(
            (feedback["notes"].removeprefix("usefulness: "), feedback["failure_class"])
        )
    usefulness = Counter({value: 0 for value in PILOT_USEFULNESS})
    failures: Counter[str] = Counter()
    conflicts = 0
    for assessments in by_request.values():
        if len(assessments) != 1:
            conflicts += 1
            continue
        value, failure = next(iter(assessments))
        usefulness[value] += 1
        failures[failure] += 1
    assessed = len(by_request)
    return {
        "evidence_scope": "SUPPLIED_ROSTER_AND_RECORDS_ONLY",
        "eligible": len(eligible),
        "assessed": assessed,
        "unambiguous": assessed - conflicts,
        "missing": len(eligible) - assessed,
        "conflicting": conflicts,
        "outside_roster": len(outside),
        "duplicate_records": duplicates,
        "ignored_comparative_records": ignored,
        "completion_ratio": assessed / len(eligible) if eligible else None,
        "usefulness": dict(usefulness),
        "failure_classes": dict(sorted(failures.items())),
    }
