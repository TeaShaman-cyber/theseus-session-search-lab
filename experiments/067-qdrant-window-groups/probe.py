"""Synthetic-only exact source grouping qualification on existing Qdrant lab."""

import hashlib
import json
import math
import runpy
import uuid

from session_search.qdrant_index import canonical, vector_sha
from session_search.semantic_transport import QdrantHTTPTransport
from session_search.user2_windows import WINDOW_RECIPE

donor = runpy.run_path("experiments/044-semantic-search-live/probe.py")
api, inventory, require, timed = (
    donor[k] for k in ("api", "inventory", "require", "timed")
)
NAME = "theseus-ss486-window-groups-067"
COLLECTION = "/collections/" + NAME
QUERY = [1.0] + [0.0] * 383
TOLERANCE = 1e-5


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def point(source, window, count, score, generations):
    key = digest("synthetic-source:" + str(source))
    start = window * 473
    end = start + (505 if window < count - 1 else 120)
    identity = digest(f"{WINDOW_RECIPE}:{key}:{start}:{end}")
    vector = canonical([score, math.sqrt(1 - score**2)] + [0.0] * 382)
    return {
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, identity)),
        "vector": vector,
        "payload": {
            "recipe": WINDOW_RECIPE,
            "source_sha": key,
            "window_key": identity,
            "start": start,
            "end": end,
            "vector_sha": vector_sha(vector),
            "generations": generations,
        },
    }


def fixture():
    # 170 windows of one source outrank every other source.
    rows = [point(0, i, 170, 0.995 - i * 0.0001, ["g1", "g2"]) for i in range(170)]
    for i in range(1, 56):
        generations = ["g1", "g2"] if i < 53 else ["g1"]
        rows.append(point(i, 0, 1, 0.80 - i * 0.01, generations))
    for i in range(56, 59):
        rows.append(point(i, 0, 1, 0.82 - (i - 56) * 0.004, ["g2"]))
    # Exact tied maxima in distinct groups, below the top50 cutoff.
    rows.extend(point(i, 0, 1, 0.1, ["ties"]) for i in range(60, 64))
    return rows


def request(generation, limit):
    return {
        "query": QUERY,
        "filter": {"must": [{"key": "generations", "match": {"value": generation}}]},
        "limit": limit,
        "params": {"exact": True, "quantization": {"ignore": True}},
        "with_payload": True,
        "with_vector": True,
    }


def reference(points, generation):
    best = {}
    for p in points:
        if generation not in p["payload"]["generations"]:
            continue
        key = p["payload"]["source_sha"]
        score = math.fsum(a * b for a, b in zip(QUERY, p["vector"], strict=True))
        if key not in best or score > best[key][0]:
            best[key] = (score, p)
    return best


def check_grouped(transport, points, generation, limit):
    expected = reference(points, generation)
    body = {**request(generation, limit), "group_by": "source_sha", "group_size": 1}
    result, elapsed = timed(
        lambda: transport("POST", "/points/query/groups?consistency=all", body)
    )
    groups = result["groups"]
    require(len(groups) == min(limit, len(expected)), "GROUP_COUNT")
    seen = set()
    observed = []
    errors = []
    for group in groups:
        key = group["id"]
        require(
            key in expected and key not in seen and len(group["hits"]) == 1,
            "GROUP_ROSTER",
        )
        seen.add(key)
        row = group["hits"][0]
        score, wanted = expected[key]
        require(
            row["id"] == wanted["id"] and row["payload"] == wanted["payload"],
            "WINNING_POINT",
        )
        require(
            vector_sha(row["vector"]) == wanted["payload"]["vector_sha"],
            "VECTOR_READBACK",
        )
        error = abs(row["score"] - score)
        require(error <= TOLERANCE, "SCORE")
        errors.append(error)
        observed.append(row["score"])
    scores = sorted((s for s, _ in expected.values()), reverse=True)[:limit]
    require(
        all(abs(a - b) <= TOLERANCE for a, b in zip(observed, scores, strict=True)),
        "EXACT_GROUP_RANK",
    )
    return {
        "generation": generation,
        "limit": limit,
        "groups": len(groups),
        "max_score_error": max(errors, default=0),
        "wall_ms": elapsed,
    }


def run():
    before = inventory()
    require(NAME not in before, "COLLECTION_EXISTS")
    created = False
    try:
        require(
            api(COLLECTION, {"vectors": {"size": 384, "distance": "Dot"}}, "PUT")
            is True,
            "CREATE",
        )
        created = True
        for field in ("generations", "source_sha"):
            require(
                api(
                    COLLECTION + "/index?wait=true",
                    {"field_name": field, "field_schema": "keyword"},
                    "PUT",
                )["status"]
                == "completed",
                "INDEX",
            )
        transport = QdrantHTTPTransport(donor["BASE"] + COLLECTION)
        points = fixture()
        for start in range(0, len(points), 64):
            require(
                transport(
                    "PUT",
                    "/points?wait=true&ordering=strong",
                    {"points": points[start : start + 64]},
                )["status"]
                == "completed",
                "STORE",
            )
        ordinary = transport(
            "POST", "/points/query?consistency=all", request("g1", 50)
        )["points"]
        require(
            len(ordinary) == 50
            and len({p["payload"]["source_sha"] for p in ordinary}) == 1,
            "CROWDING_CONTROL",
        )
        checks = [
            check_grouped(transport, points, g, k)
            for g in ("g1", "g2")
            for k in (5, 20, 50, 60)
        ]
        checks.extend(check_grouped(transport, points, "ties", k) for k in (2, 4, 5))
        checks.append(check_grouped(transport, points, "absent", 5))
        result = {
            "status": "PASS",
            "scope": "synthetic-only native exact grouping, not production adapter",
            "points": len(points),
            "generation_groups": [len(reference(points, g)) for g in ("g1", "g2")],
            "long_source_windows": 170,
            "ordinary_top50_distinct_sources": 1,
            "native_top50_distinct_sources": 50,
            "reused_point_memberships": sum(
                set(p["payload"]["generations"]) == {"g1", "g2"} for p in points
            ),
            "checks": checks,
            "exact_scalar_group_score_parity": True,
            "tie_policy": "equal-score groups may be returned in any order/subset at cutoff",
        }
    finally:
        if created:
            require(api(COLLECTION, method="DELETE") is True, "DELETE")
            require(inventory() == before, "INVENTORY_RESTORE")
    result["collection_inventory_restored"] = True
    return result


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True, indent=2))
