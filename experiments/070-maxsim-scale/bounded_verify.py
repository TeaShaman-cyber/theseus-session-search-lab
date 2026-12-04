"""Offline-testable bounded verification; only aggregate evidence is retained."""

import math

MAX_WINDOWS = 256
TOLERANCE = 1e-5


def require(condition, code):
    if not condition:
        raise ValueError(code)


def batches(counts):
    start = weight = 0
    for i, count in enumerate(counts):
        if weight + count > MAX_WINDOWS:
            yield start, i, weight
            start, weight = i, 0
        weight += count
    if counts:
        yield start, len(counts), weight


def verify_batch(read, hits, counts, verify, start, end):
    selected = hits[start:end]
    ids = [hit["id"] for hit in selected]
    rows = read(ids)
    require(
        len(rows) == len(ids) and {r["id"] for r in rows} == set(ids), "READBACK_ROSTER"
    )
    by_id = {r["id"]: r for r in rows}
    maximum = 0.0
    for i in range(start, end):
        hit = hits[i]
        row = by_id[hit["id"]]
        require(row["payload"] == hit["payload"], "READBACK_PAYLOAD")
        matrix = row.get("vector")
        require(
            isinstance(matrix, list) and len(matrix) == counts[i], "READBACK_MATRIX"
        )
        error = verify(hit, i, matrix)
        require(
            type(error) in (float, int)
            and math.isfinite(error)
            and 0 <= error <= TOLERANCE,
            "READBACK_SCORE",
        )
        maximum = max(maximum, error)
    return maximum


def verify_readback(read, hits, counts, verify):
    """Check all admitted documents in disjoint batches; return no matrices.

    The verifier must consume each matrix synchronously without retaining it.
    This bounds logical matrix windows retained by this function, not RSS or
    the underlying transport's parser memory. Counts must come from the trusted
    expected roster rather than an unverified provider payload.
    """
    require(
        len(hits) == len(counts) and len({h["id"] for h in hits}) == len(hits),
        "READBACK_ROSTER",
    )
    require(
        all(type(n) is int and 1 <= n <= MAX_WINDOWS for n in counts), "READBACK_BUDGET"
    )
    maximum = peak = calls = 0
    for start, end, weight in batches(counts):
        maximum = max(maximum, verify_batch(read, hits, counts, verify, start, end))
        peak = max(peak, weight)
        calls += 1
    return {
        "verified_documents": len(hits),
        "verified_windows": sum(counts),
        "peak_batch_windows": peak,
        "calls": calls,
        "max_error": maximum,
    }
