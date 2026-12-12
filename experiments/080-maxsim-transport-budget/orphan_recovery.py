"""Explicit operator-only reconciliation of proven uncommitted points.

Caller must independently establish the full committed identity set, exact
abandoned generation, and exclusive writer custody. Not a normal stage path.
"""
from session_search.local_semantic import require
from session_search.maxsim_matrix import MatrixIdentity, verify_matrix
from session_search.qdrant_index import checked_generation
from session_search.user2_windows import MAX_STREAM_WINDOWS


def recover_orphans(index, abandoned_generation, target_generation, items,
                    committed, archive):
    abandoned_generation = checked_generation(abandoned_generation)
    target_generation = checked_generation(target_generation)
    require(abandoned_generation != target_generation, "ORPHAN_GENERATION")
    expected = {identity.spec.text_sha: (identity, point)
                for identity, point in items}
    require(0 < len(expected) == len(items) <= 64, "ORPHAN_ROSTER")
    require(not set(expected).intersection(committed), "ORPHAN_COMMITTED")
    require(sum(len(i.spec.intervals) for i, _ in items) <= MAX_STREAM_WINDOWS,
            "WINDOW_REQUEST_BUDGET")
    old = index._read(list(expected))
    require(set(old) == set(expected), "ORPHAN_ROSTER")
    for key, (identity, point) in expected.items():
        row = old[key]
        payload = row.get("payload")
        require(isinstance(payload, dict), "POINT_SCHEMA")
        require(payload.get("generations") == [abandoned_generation],
                "ORPHAN_MEMBERSHIP")
        original = MatrixIdentity(identity.spec, payload["matrix_sha"])
        verify_matrix(row, original, abandoned_generation)
        require(original != identity, "ORPHAN_ALREADY_MATCHES")
        verify_matrix(point, identity, target_generation)
        require(point["payload"]["generations"] == [target_generation],
                "ORPHAN_MEMBERSHIP")
    archive(old)
    require(index._read(list(expected)) == old, "ORPHAN_CHANGED")
    index._completed("PUT", "/points?wait=true&ordering=strong",
                     {"points": [point for _, point in items]})
    observed = index._read(list(expected))
    require(set(observed) == set(expected), "ORPHAN_ROSTER")
    for key, (identity, _) in expected.items():
        verify_matrix(observed[key], identity, target_generation)
        require(observed[key]["payload"]["generations"] == [target_generation],
                "ORPHAN_MEMBERSHIP")
    return len(expected)
