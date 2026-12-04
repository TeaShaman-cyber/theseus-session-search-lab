"""Bounded synthetic comparison of exact native grouped search and MaxSim.
No private vectors; both collections are disposable and inventory is restored.
"""

import hashlib
import json
import math
import runpy
import sys
import time
import uuid

import numpy as np

from session_search.semantic_transport import QdrantHTTPTransport

donor = runpy.run_path("experiments/067-qdrant-window-groups/probe.py")
api, inventory, require, timed = (
    donor[k] for k in ("api", "inventory", "require", "timed")
)
BASE = donor["donor"]["BASE"]
RECIPE = donor["WINDOW_RECIPE"]
TOL = 1e-5
NAMES = ["theseus-ss486-scale-group-070", "theseus-ss486-scale-maxsim-070"]


def size(obj):
    return len(json.dumps(obj, separators=(",", ":"), allow_nan=False).encode())


def uid(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, RECIPE + ":" + key))


def fixture():
    # Approximate retained histogram at 4096 sources, plus explicit long-source stress.
    counts = (
        [1] * 3158
        + [2] * 441
        + [3] * 293
        + [4] * 147
        + [6] * 46
        + [12] * 9
        + [24]
        + [170]
    )
    require(len(counts) == 4096, "FIXTURE_COUNT")
    counts[:4] = [170] * 4
    rng = np.random.default_rng(486070)
    data = rng.standard_normal((sum(counts), 384), dtype=np.float32)
    offsets = np.concatenate(([0], np.cumsum(counts)))
    # Five long sources win the stress query, with separated maxima.
    for j, i in enumerate((0, 1, 2, 3, len(counts) - 1)):
        data[offsets[i] : offsets[i + 1], 0] = 100.0 - j * 8
    data /= np.linalg.norm(data, axis=1, keepdims=True)
    keys = [
        hashlib.sha256(f"synthetic-scale-070:{i}".encode()).hexdigest()
        for i in range(len(counts))
    ]
    q = rng.standard_normal(384, dtype=np.float32)
    q /= np.linalg.norm(q)
    stress = np.zeros(384, dtype=np.float32)
    stress[0] = 1
    return counts, offsets, data, keys, [q, stress]


def records(counts, offsets, data, keys, multi):
    for i, key in enumerate(keys):
        rows = data[offsets[i] : offsets[i + 1]]
        if multi:
            yield (
                {
                    "id": uid(key),
                    "vector": rows.tolist(),
                    "payload": {
                        "source_sha": key,
                        "recipe": RECIPE,
                        "windows": len(rows),
                        "generations": ["g1"],
                    },
                },
                len(rows),
            )
        else:
            for j, row in enumerate(rows):
                yield (
                    {
                        "id": uid(key + ":" + str(j)),
                        "vector": row.tolist(),
                        "payload": {
                            "source_sha": key,
                            "recipe": RECIPE,
                            "window": j,
                            "generations": ["g1"],
                        },
                    },
                    1,
                )


def upload(transport, rows):
    batch = []
    windows = 0
    calls = 0
    start = time.monotonic()
    for row, n in rows:
        if batch and windows + n > 128:
            require(
                transport(
                    "PUT", "/points?wait=true&ordering=strong", {"points": batch}
                )["status"]
                == "completed",
                "STORE",
            )
            calls += 1
            batch = []
            windows = 0
        batch.append(row)
        windows += n
    if batch:
        require(
            transport("PUT", "/points?wait=true&ordering=strong", {"points": batch})[
                "status"
            ]
            == "completed",
            "STORE",
        )
        calls += 1
    return {"calls": calls, "wall_s": round(time.monotonic() - start, 3)}


def digest_vec(v):
    return hashlib.sha256(np.asarray(v, dtype="<f4").tobytes()).hexdigest()


def query_body(q, k, multi, with_vector):
    body = {
        "query": [q.tolist()] if multi else q.tolist(),
        "filter": {"must": [{"key": "generations", "match": {"value": "g1"}}]},
        "limit": k,
        "params": {"exact": True, "quantization": {"ignore": True}},
        "with_payload": True,
        "with_vector": with_vector,
    }
    if not multi:
        body.update(group_by="source_sha", group_size=1)
    return body


def extract(result, multi):
    return result["points"] if multi else [g["hits"][0] for g in result["groups"]]


def reference(data, offsets, q):
    score = data.astype(np.float64) @ q.astype(np.float64)
    maxima = np.maximum.reduceat(score, offsets[:-1])
    return score, maxima


def check_scores(hits, k, keys, indices, maxima):
    require(len(hits) == k, "GROUP_COUNT")
    found = [indices[h["payload"]["source_sha"]] for h in hits]
    require(len(set(found)) == k, "DUPLICATE_GROUP")
    expected = np.sort(maxima)[::-1][:k]
    observed = np.array([h["score"] for h in hits])
    err = max(
        float(np.max(np.abs(observed - expected))),
        float(np.max(np.abs(observed - maxima[found]))),
    )
    require(err <= TOL, "RANK_SCORE")
    return found, err


def verify_vectors(hits, found, multi, data, offsets, score, maxima):
    error = 0.0
    for hit, i in zip(hits, found, strict=True):
        if multi:
            require(
                digest_vec(hit["vector"])
                == digest_vec(data[offsets[i] : offsets[i + 1]]),
                "MATRIX",
            )
            local = int(np.argmax(score[offsets[i] : offsets[i + 1]]))
        else:
            local = hit["payload"]["window"]
            require(
                type(local) is int and 0 <= local < offsets[i + 1] - offsets[i],
                "WINDOW",
            )
            require(
                digest_vec(hit["vector"]) == digest_vec(data[offsets[i] + local]),
                "VECTOR",
            )
        error = max(error, abs(float(score[offsets[i] + local]) - float(maxima[i])))
    require(error <= TOL, "WINNER")
    return error


def fetch(transport, hits, found, counts):
    # Bound readback by window count, rather than point count. One long matrix fits.
    batches = []
    batch = []
    weight = 0
    for h, i in zip(hits, found, strict=True):
        if batch and weight + counts[i] > 256:
            batches.append(batch)
            batch = []
            weight = 0
        batch.append(h["id"])
        weight += counts[i]
    if batch:
        batches.append(batch)
    by_id = {}
    total = 0
    elapsed = 0.0
    for ids in batches:
        rows, ms = timed(
            lambda: transport(
                "POST",
                "/points?consistency=all",
                {"ids": ids, "with_vector": True, "with_payload": True},
            )
        )
        require(
            len(rows) == len(ids) and {r["id"] for r in rows} == set(ids),
            "READBACK_ROSTER",
        )
        by_id.update({r["id"]: r for r in rows})
        total += size(rows)
        elapsed += ms
    verified = []
    for h in hits:
        row = by_id[h["id"]]
        require(row["payload"] == h["payload"], "READBACK_PAYLOAD")
        verified.append({**h, "vector": row["vector"]})
    return verified, {"calls": len(batches), "bytes": total, "ms": round(elapsed, 3)}


def run_arm(name, multi, counts, offsets, data, keys, queries):
    path = "/collections/" + name
    vectors = {"size": 384, "distance": "Dot"}
    if multi:
        vectors["multivector_config"] = {"comparator": "max_sim"}
    require(
        api(path, {"vectors": vectors, "hnsw_config": {"m": 0}}, "PUT") is True,
        "CREATE",
    )
    try:
        for field in ("generations", "source_sha"):
            require(
                api(
                    path + "/index?wait=true",
                    {"field_name": field, "field_schema": "keyword"},
                    "PUT",
                )["status"]
                == "completed",
                "INDEX",
            )
        transport = QdrantHTTPTransport(BASE + path)
        receipt = upload(transport, records(counts, offsets, data, keys, multi))
        expect = len(counts) if multi else len(data)
        require(
            transport("POST", "/points/count", {"exact": True})["count"] == expect,
            "POINT_COUNT",
        )
        endpoint = (
            "/points/query" if multi else "/points/query/groups"
        ) + "?consistency=all"
        indices = {key: i for i, key in enumerate(keys)}
        checks = []
        for name, q in zip(("random", "long_source_stress"), queries, strict=True):
            scores, maxima = reference(data, offsets, q)
            for k in (5, 20, 50):
                result, ms = timed(
                    lambda: transport("POST", endpoint, query_body(q, k, multi, False))
                )
                hits = extract(result, multi)
                if len(hits) != k:
                    require(not multi and len(hits) < k, "UNEXPECTED_GROUP_COUNT")
                    checks.append(
                        {
                            "query": name,
                            "k": k,
                            "returned": len(hits),
                            "query_only_ms": ms,
                            "query_only_bytes": size(result),
                            "status": "INCOMPLETE_GROUP_ROSTER",
                        }
                    )
                    continue
                found, error = check_scores(hits, k, keys, indices, maxima)
                result_row = {
                    "query": name,
                    "k": k,
                    "returned": len(hits),
                    "status": "PASS",
                    "query_only_ms": ms,
                    "query_only_bytes": size(result),
                    "max_rank_score_error": error,
                    "selected_windows": sum(counts[i] for i in found),
                }
                if multi:
                    full, fetch_stats = fetch(transport, hits, found, counts)
                    verify_vectors(full, found, True, data, offsets, scores, maxima)
                    result_row["bounded_readback"] = fetch_stats
                try:
                    full, full_ms = timed(
                        lambda: transport(
                            "POST", endpoint, query_body(q, k, multi, True)
                        )
                    )
                except RuntimeError as exc:
                    require(
                        multi and str(exc) == "QDRANT_HTTP_RESPONSE_LIMIT",
                        "UNEXPECTED_FAILURE",
                    )
                    result_row["direct_vector_result"] = "RESPONSE_LIMIT"
                else:
                    full_hits = extract(full, multi)
                    if len(full_hits) != k:
                        require(
                            not multi and len(full_hits) < k, "UNEXPECTED_GROUP_COUNT"
                        )
                        result_row.update(
                            direct_vector_result="INCOMPLETE_GROUP_ROSTER",
                            direct_returned=len(full_hits),
                        )
                        checks.append(result_row)
                        continue
                    ids, error = check_scores(full_hits, k, keys, indices, maxima)
                    verify_vectors(full_hits, ids, multi, data, offsets, scores, maxima)
                    result_row.update(
                        direct_vector_result="PASS",
                        direct_vector_ms=full_ms,
                        direct_vector_bytes=size(full),
                    )
                checks.append(result_row)
        return {"points": expect, "upload": receipt, "checks": checks}
    finally:
        require(api(path, method="DELETE") is True, "DELETE")


def run():
    before = inventory()
    require(not set(NAMES) & set(before), "COLLECTION_EXISTS")
    counts, offsets, data, keys, queries = fixture()
    arms = {}
    for name, multi in zip(NAMES, (False, True), strict=True):
        arms["maxsim" if multi else "grouped"] = run_arm(
            name, multi, counts, offsets, data, keys, queries
        )
    require(inventory() == before, "INVENTORY_RESTORE")
    return {
        "status": "PASS",
        "scope": "4096 synthetic sources with approximate histogram and five170-window stress sources; dense FP32; exact queries, no private vectors",
        "sources": len(counts),
        "windows": len(data),
        "arms": arms,
        "collection_inventory_restored": True,
        "response_limit_bytes": 4000000,
    }


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True, indent=2))
