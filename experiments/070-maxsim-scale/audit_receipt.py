"""Audit the recorded aggregate evidence only; no live service calls."""

import json
import math
from pathlib import Path

CASES = {(q, k) for q in ("random", "long_source_stress") for k in (5, 20, 50)}
TOLERANCE = 1e-5


def require(condition, code):
    if not condition:
        raise ValueError(code)


def positive_int(value):
    return type(value) is int and value > 0


def score_ok(value):
    return (
        type(value) in (float, int) and math.isfinite(value) and 0 <= value <= TOLERANCE
    )


def classify_arm(name, arm):
    checks = arm["checks"]
    require(
        len(checks) == len(CASES) and {(r["query"], r["k"]) for r in checks} == CASES,
        "CASE_ROSTER",
    )
    failures = []
    refusals = 0
    passed = 0
    for row in checks:
        k, returned = row["k"], row["returned"]
        require(type(returned) is int and 0 <= returned <= k, "CASE_COUNT")
        case = {"query": row["query"], "requested": k, "returned": returned}
        if row["status"] == "INCOMPLETE_GROUP_ROSTER":
            require(returned < k, "CASE_COUNT")
            failures.append(case)
            continue
        require(row["status"] == "PASS" and returned == k, "CASE_COUNT")
        require(score_ok(row.get("max_rank_score_error")), "SCORE_ERROR")
        direct = row.get("direct_vector_result")
        require(
            direct in ("PASS", "RESPONSE_LIMIT", "INCOMPLETE_GROUP_ROSTER"),
            "DIRECT_RESULT",
        )
        if name == "maxsim":
            evidence = row.get("bounded_readback", {})
            require(
                positive_int(evidence.get("calls"))
                and positive_int(evidence.get("bytes")),
                "READBACK_EVIDENCE",
            )
        if direct == "RESPONSE_LIMIT":
            require(name == "maxsim", "DIRECT_RESULT")
            refusals += 1
        elif direct == "INCOMPLETE_GROUP_ROSTER":
            require(
                type(row.get("direct_returned")) is int
                and 0 <= row["direct_returned"] < k,
                "CASE_COUNT",
            )
            failures.append({**case, "returned": row["direct_returned"]})
            continue
        else:
            require(positive_int(row.get("direct_vector_bytes")), "READBACK_EVIDENCE")
        passed += 1
    return {
        "qualification": "REJECTED" if failures else "PASS",
        "passed_cases": passed,
        "total_cases": len(checks),
        "incomplete_cases": failures,
        "direct_response_refusals": refusals,
    }


def classify(receipt):
    require(receipt.get("status") == "PASS", "EXECUTION_NOT_COMPLETED")
    require(
        receipt.get("sources") == 4096 and receipt.get("windows") == 6761,
        "FIXTURE_ROSTER",
    )
    require(set(receipt["arms"]) == {"grouped", "maxsim"}, "ARM_ROSTER")
    require(
        receipt["arms"]["grouped"]["points"] == receipt["windows"]
        and receipt["arms"]["maxsim"]["points"] == receipt["sources"],
        "POINT_ROSTER",
    )
    restored = receipt.get("collection_inventory_restored") is True
    return {
        "execution": "COMPLETED",
        "evidence_scope": "OFFLINE_RECORDED_AGGREGATES_ONLY",
        "arms": {
            name: classify_arm(name, arm) for name, arm in receipt["arms"].items()
        },
        "cleanup": "RECORDED_RESTORED" if restored else "NOT_CONFIRMED",
        "lab_completion_accepted": restored,
        "live_service_rechecked": False,
    }


if __name__ == "__main__":
    print(
        json.dumps(
            classify(json.loads(Path(__file__).with_name("result.json").read_text())),
            sort_keys=True,
            indent=2,
        )
    )
