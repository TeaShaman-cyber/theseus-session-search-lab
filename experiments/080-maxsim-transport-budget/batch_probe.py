"""Offline batch transport candidate; NOT production stage implementation."""
import copy
import json
from collections import defaultdict
from unittest.mock import patch

from probe import MeteredIndex, make_index
from session_search.local_semantic import require
from session_search.maxsim_matrix import matrix_point_id, verify_matrix
from session_search.maxsim_index import _batches
from session_search.qdrant_index import checked_generation, MAX_GENERATIONS
from test_maxsim_index import point
from test_qdrant_index import basis


def batch_stage(index, items, generation):
    generation = checked_generation(generation)
    expected = {identity.spec.text_sha: identity for identity, _ in items}
    require(len(expected) == len(items), "DUPLICATE")
    supplied = {identity.spec.text_sha: p for identity, p in items}
    for keys in _batches(expected, expected):
        index._check_collection()
        old = index._read(keys)
        new, groups, memberships = [], defaultdict(list), {}
        for key in keys:
            identity, p = expected[key], supplied[key]
            if p is not None:
                verify_matrix(p, identity, generation)
                require(p["payload"]["generations"] == [generation], "GENERATION_ROSTER")
            if key not in old:
                require(p is not None, "MISSING_MATRIX")
                new.append(p)
                memberships[key] = [generation]
            else:
                members = old[key]["payload"]["generations"]
                require(isinstance(members, list) and members, "GENERATION_ROSTER")
                verify_matrix(old[key], identity, members[0])
                gs = sorted(set(members + [generation]))
                require(len(gs) <= MAX_GENERATIONS, "GENERATION_ROSTER")
                memberships[key] = gs
                if gs != members:
                    groups[tuple(gs)].append(matrix_point_id(key))
        if new:
            index._completed("PUT", "/points?wait=true&ordering=strong", {"points": new})
        for gs, ids in groups.items():
            index._completed("POST", "/points/payload?wait=true&ordering=strong",
                             {"points": ids, "payload": {"generations": list(gs)}})
        observed = index._read(keys)
        require(set(observed) == set(keys), "MISSING_MATRIX")
        for key in keys:
            verify_matrix(observed[key], expected[key], generation)
            require(observed[key]["payload"]["generations"] == memberships[key],
                    "MEMBERSHIP_READBACK")


def fixture():
    initial, items = {}, []
    for i in range(64):
        n = (1, 2, 5)[i % 3]
        p, identity = point(f"synthetic-{i}", n, "g2")
        if i % 2:
            old, prior = point(f"synthetic-{i}", n, "g1")
            assert prior == identity
            if i % 4 == 3:
                old["payload"]["generations"].append("g0")
            initial[old["id"]] = old
            items.append((identity, None))
        else:
            items.append((identity, p))
    return initial, items


def main():
    initial, items = fixture()
    expected = {identity.spec.text_sha: identity for identity, _ in items}
    old, new = MeteredIndex(initial), MeteredIndex(initial)
    single, bulk = make_index(old), make_index(new)
    for identity, p in items:
        single.stage(identity, "g2", point=p)
    batch_stage(bulk, items, "g2")
    assert old.points == new.points
    assert single.members(expected, "g2") == bulk.members(expected, "g2") == 64
    report = {"scope": "64 synthetic documents, 1/2/5 windows; same matrix verification",
              "single": dict(old.count), "batch": dict(new.count), "exact_points_equal": True}
    for scenario in ("corrupt_prior", "missing_prior", "lost_write_reply", "missing_readback"):
        transport = MeteredIndex(initial)
        index = make_index(transport)
        key = items[1][0].spec.text_sha
        pid = matrix_point_id(key)
        if scenario == "corrupt_prior":
            transport.points[pid]["vector"][0] = basis(3)
        elif scenario == "missing_prior":
            transport.points.pop(pid)
        before = copy.deepcopy(transport.points)
        original = index._completed
        read = index._read
        def lost(*args, original=original, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("SIMULATED_LOST_REPLY")
        def missing(keys, read=read, key=key):
            result = read(keys)
            if set(result) == set(keys):
                result.pop(key, None)
            return result
        try:
            if scenario == "lost_write_reply":
                with patch.object(index, "_completed", side_effect=lost):
                    batch_stage(index, items, "g2")
            elif scenario == "missing_readback":
                with patch.object(index, "_read", side_effect=missing):
                    batch_stage(index, items, "g2")
            else:
                batch_stage(index, items, "g2")
            raise AssertionError("fault accepted")
        except (RuntimeError, ValueError) as exc:
            if scenario in ("corrupt_prior", "missing_prior"):
                assert transport.points == before
            if scenario == "lost_write_reply":
                # Fake-store-only retry after caller's explicit reconciliation.
                batch_stage(index, items, "g2")
                assert transport.points == old.points
            report[scenario] = str(exc)
    return report


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, sort_keys=True))
