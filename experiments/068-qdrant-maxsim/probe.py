"""Compare native grouped windows with native document MaxSim, synthetic only."""

from collections import defaultdict
import json
import math
import runpy
import uuid

d = runpy.run_path("experiments/067-qdrant-window-groups/probe.py")
api, inventory, require, timed, fixture = (
    d[k] for k in ("api", "inventory", "require", "timed", "fixture")
)
NAMES = ["theseus-ss486-maxsim-068", "theseus-ss486-group-068"]
QUERY = d["QUERY"]
TOL = 1e-5


def docs(points):
    by = defaultdict(list)
    for p in points:
        by[p["payload"]["source_sha"]].append(p)
    result = []
    for key, rows in by.items():
        rows.sort(key=lambda p: p["payload"]["start"])
        first = rows[0]["payload"]
        require(
            all(p["payload"]["generations"] == first["generations"] for p in rows),
            "MEMBERSHIP",
        )
        result.append(
            {
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, first["recipe"] + ":" + key)),
                "vector": [p["vector"] for p in rows],
                "payload": {
                    "source_sha": key,
                    "recipe": first["recipe"],
                    "generations": first["generations"],
                    "intervals": [
                        [p["payload"]["start"], p["payload"]["end"]] for p in rows
                    ],
                },
            }
        )
    return result


def scalar(q, v):
    return math.fsum(a * b for a, b in zip(q, v, strict=True))


def check(q, gen, limit, ds, paths):
    expected = {
        p["payload"]["source_sha"]: max(scalar(q, v) for v in p["vector"])
        for p in ds
        if gen in p["payload"]["generations"]
    }
    scores = sorted(expected.values(), reverse=True)[:limit]
    output = []
    for multivector, path in zip((True, False), paths, strict=True):
        body = {**d["request"](gen, limit), "query": [q] if multivector else q}
        if not multivector:
            body.update(group_by="source_sha", group_size=1)
        res, ms = timed(
            lambda: api(
                path
                + ("/points/query" if multivector else "/points/query/groups")
                + "?consistency=all",
                body,
                "POST",
            )
        )
        hits = res["points"] if multivector else [g["hits"][0] for g in res["groups"]]
        keys = [p["payload"]["source_sha"] for p in hits]
        require(len(keys) == len(set(keys)) == len(scores), "ROSTER")
        errors = []
        for p, s in zip(hits, scores, strict=True):
            key = p["payload"]["source_sha"]
            require(key in expected, "FOREIGN")
            vs = p["vector"] if multivector else [p["vector"]]
            score = max(scalar(q, v) for v in vs)
            errors.extend(
                [
                    abs(p["score"] - s),
                    abs(p["score"] - expected[key]),
                    abs(p["score"] - score),
                ]
            )
            if multivector:
                original = next(x for x in ds if x["payload"]["source_sha"] == key)
                require(p["payload"] == original["payload"], "MATRIX_PAYLOAD")
                require(
                    [d["vector_sha"](v) for v in p["vector"]]
                    == [d["vector_sha"](v) for v in original["vector"]],
                    "MATRIX_FP32_READBACK",
                )
        require(max(errors, default=0) <= TOL, "SCORE")
        output.append(
            {
                "groups": len(hits),
                "max_error": max(errors, default=0),
                "serialized_result_bytes": len(
                    json.dumps(res, separators=(",", ":")).encode()
                ),
                "wall_ms": ms,
            }
        )
    return {
        "generation": gen,
        "limit": limit,
        "query_sign": q[0],
        "multivector": output[0],
        "grouped": output[1],
    }


def run():
    before = inventory()
    require(not set(NAMES) & set(before), "COLLECTION_EXISTS")
    paths = ["/collections/" + n for n in NAMES]
    created = []
    points = fixture()
    ds = docs(points)
    try:
        for i, path in enumerate(paths):
            config = {"size": 384, "distance": "Dot"}
            if i == 0:
                config["multivector_config"] = {"comparator": "max_sim"}
            require(
                api(path, {"vectors": config, "hnsw_config": {"m": 0}}, "PUT") is True,
                "CREATE",
            )
            created.append(path)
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
            records = ds if i == 0 else points
            batches = (
                [[row] for row in records]
                if i == 0
                else [records[j : j + 64] for j in range(0, len(records), 64)]
            )
            for batch in batches:
                require(
                    api(
                        path + "/points?wait=true&ordering=strong",
                        {"points": batch},
                        "PUT",
                    )["status"]
                    == "completed",
                    "STORE",
                )
        checks = [
            check(q, g, k, ds, paths)
            for q in (QUERY, [-x for x in QUERY])
            for g in ("g1", "g2")
            for k in (5, 20, 50, 60)
        ]
        checks.extend(
            check(QUERY, g, k, ds, paths)
            for g, k in (("ties", 2), ("ties", 5), ("absent", 5))
        )
        result = {
            "status": "PASS",
            "scope": "synthetic native MaxSim vs grouped exact; no production adapter",
            "window_points": len(points),
            "document_points": len(ds),
            "checks": checks,
            "all_vectors_readback": True,
            "hnsw_m": 0,
        }
    finally:
        for path in reversed(created):
            require(api(path, method="DELETE") is True, "DELETE")
        require(inventory() == before, "INVENTORY_RESTORE")
    result["collection_inventory_restored"] = True
    return result


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True, indent=2))
