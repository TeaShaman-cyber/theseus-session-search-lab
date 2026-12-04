"""Synthetic MaxSim payload-only generation delta versus independent rebuild."""

import copy
import json
import math
import runpy

d = runpy.run_path("experiments/068-qdrant-maxsim/probe.py")
api, inventory, require, docs, scalar = (
    d[k] for k in ("api", "inventory", "require", "docs", "scalar")
)
fixture = d["fixture"]
q = d["QUERY"]
TOL = 1e-5
NAMES = ["theseus-ss486-delta-069", "theseus-ss486-fresh-069"]


def store(path, rows):
    for row in rows:
        require(
            api(path + "/points?wait=true&ordering=strong", {"points": [row]}, "PUT")[
                "status"
            ]
            == "completed",
            "STORE",
        )


def search(path, generation, query):
    out = api(
        path + "/points/query?consistency=all",
        {
            "query": [query],
            "filter": {
                "must": [{"key": "generations", "match": {"value": generation}}]
            },
            "limit": 20,
            "params": {"exact": True, "quantization": {"ignore": True}},
            "with_payload": True,
            "with_vector": True,
        },
        "POST",
    )["points"]
    return out


def check(rows, expected, query):
    by_id = {r["id"]: r for r in expected}
    require(
        len(rows) == len(by_id) and len({r["id"] for r in rows}) == len(rows), "ROSTER"
    )
    result = []
    for r in rows:
        original = by_id[r["id"]]
        actual = r["vector"]
        require(
            [d["d"]["vector_sha"](v) for v in actual]
            == [d["d"]["vector_sha"](v) for v in original["vector"]],
            "VECTOR_CHANGED",
        )
        require(
            r["payload"]["intervals"] == original["payload"]["intervals"], "INTERVAL"
        )
        score = max(scalar(query, v) for v in original["vector"])
        require(abs(r["score"] - score) <= TOL, "SCORE")
        result.append((r["id"], r["score"]))
    require(all(a[1] >= b[1] for a, b in zip(result, result[1:])), "ORDER")
    return result


def run():
    before = inventory()
    require(not set(NAMES) & set(before), "COLLECTION_EXISTS")
    paths = ["/collections/" + n for n in NAMES]
    created = []
    ds = docs(fixture())
    # Long winner and two other sources in g1; one new source, two reused in g2.
    old = copy.deepcopy(ds[:3])
    new = copy.deepcopy(ds[3])
    for row in old:
        row["payload"]["generations"] = ["g1"]
    new["payload"]["generations"] = ["g2"]
    expected = copy.deepcopy(old[1:]) + [new]
    for row in expected:
        row["payload"]["generations"] = ["g2"]
    try:
        for path in paths:
            require(
                api(
                    path,
                    {
                        "vectors": {
                            "size": 384,
                            "distance": "Dot",
                            "multivector_config": {"comparator": "max_sim"},
                        },
                        "hnsw_config": {"m": 0},
                    },
                    "PUT",
                )
                is True,
                "CREATE",
            )
            created.append(path)
            require(
                api(
                    path + "/index?wait=true",
                    {"field_name": "generations", "field_schema": "keyword"},
                    "PUT",
                )["status"]
                == "completed",
                "INDEX",
            )
        store(paths[0], old)
        initial = check(search(paths[0], "g1", q), old, q)
        require(initial[0][0] == old[0]["id"], "OLD_WINNER")
        require(search(paths[0], "g2", q) == [], "G2_PRECONDITION")
        # Update one subset, then verify that incomplete generation is detectably incomplete.
        ids = [r["id"] for r in old[1:]]

        def attach(selected):
            require(
                api(
                    paths[0] + "/points/payload?wait=true&ordering=strong",
                    {"payload": {"generations": ["g1", "g2"]}, "points": selected},
                    "POST",
                )["status"]
                == "completed",
                "ATTACH",
            )

        attach(ids[:1])
        require(len(search(paths[0], "g2", q)) == 1, "PARTIAL_ROSTER")
        attach(ids)
        store(paths[0], [new])
        attach(ids)
        store(paths[0], [new])
        store(paths[1], expected)
        parity = 0
        for query in (q, [-x for x in q]):
            require(
                check(search(paths[0], "g1", query), old, query)
                == check(search(paths[0], "g1", query), old, query),
                "OLD_REPLAY",
            )
            actual = check(search(paths[0], "g2", query), expected, query)
            fresh = check(search(paths[1], "g2", query), expected, query)
            require(actual == fresh, "FRESH_PARITY")
            require(old[0]["id"] not in [r[0] for r in actual], "OLD_WINNER_EXCLUDED")
            parity += 1
        require(
            check(search(paths[0], "g1", q), old, q) == initial,
            "OLD_GENERATION_CHANGED",
        )
        result = {
            "status": "PASS",
            "scope": "synthetic native MaxSim delta, not operator READY",
            "old_sources": len(old),
            "new_sources": len(expected),
            "reused_sources": len(ids),
            "new_source_upserts": 1,
            "old_winner_excluded_from_g2": True,
            "partial_membership_detected": True,
            "idempotent_replay": True,
            "fresh_exact_rank_parity": parity,
            "old_generation_unchanged": True,
        }
    finally:
        for path in reversed(created):
            require(api(path, method="DELETE") is True, "DELETE")
        require(inventory() == before, "INVENTORY_RESTORE")
    result["collection_inventory_restored"] = True
    return result


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True, indent=2))
