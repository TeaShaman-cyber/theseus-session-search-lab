"""Single-writer MaxSim adapter; caller owns source/READY and collection lifecycle."""

import math

from .local_semantic import require
from .maxsim_matrix import matrix_point_id, verify_hit, verify_matrix, verify_membership
from .qdrant_index import (
    QdrantClient,
    MAX_BATCH,
    MAX_GENERATIONS,
    MAX_SEARCH_CANDIDATES,
    canonical,
    checked_generation,
    checked_key,
    checked_offset,
)
from .user2_windows import MAX_STREAM_WINDOWS


def _batches(keys, expected):
    batch: list[str] = []
    weight = 0
    for key in keys:
        count = len(expected[key].spec.intervals)
        if batch and (weight + count > MAX_STREAM_WINDOWS or len(batch) == MAX_BATCH):
            yield batch
            batch, weight = [], 0
        batch.append(key)
        weight += count
    if batch:
        yield batch


class MaxSimIndex(QdrantClient):
    """Only trusted expected identities may authorize reuse or verification."""

    def _check_collection(self):
        info = self._call("GET", "", None)
        try:
            params = info["config"]["params"]
            vectors = params["vectors"]
            valid = (
                params["replication_factor"] == 1
                and params["write_consistency_factor"] == 1
                and vectors["size"] == 384
                and vectors["distance"] == "Dot"
                and vectors.get("datatype", "float32") in (None, "float32")
                and vectors["multivector_config"]["comparator"] == "max_sim"
                and info["payload_schema"]["generations"]["data_type"] == "keyword"
            )
        except (KeyError, TypeError, AttributeError):
            valid = False
        require(valid, "COLLECTION_CONFIG")

    def _read(self, keys):
        ids = {matrix_point_id(k): k for k in keys}
        rows = self._call(
            "POST",
            "/points?consistency=all",
            {"ids": list(ids), "with_vector": True, "with_payload": True},
        )
        require(isinstance(rows, list) and len(rows) <= len(ids), "POINT_ROSTER")
        found = {}
        for row in rows:
            require(
                isinstance(row, dict)
                and isinstance(row.get("id"), str)
                and row["id"] in ids,
                "POINT_ROSTER",
            )
            key = ids[row["id"]]
            require(key not in found, "POINT_ROSTER")
            found[key] = row
        return found

    def stage(self, identity, generation, *, point=None, traceparent=None):
        """One matrix, no blind overwrite; no READY assertion."""
        return self.stage_batch(
            [(identity, point)], generation, traceparent=traceparent
        )[identity.spec.text_sha]

    def stage_batch(self, items, generation, *, repair=None, traceparent=None):
        """Validate one bounded batch before mutation; verify every matrix after it.

        Optional repair supplies a missing point for an independently trusted
        identity. Never repair corrupt or conflicting existing bytes. Caller
        retains the single-writer claim and must not checkpoint a failed batch.
        """
        generation = checked_generation(generation)
        require(0 < len(items) <= MAX_BATCH, "KEY_BATCH")
        expected = {identity.spec.text_sha: identity for identity, _ in items}
        require(len(expected) == len(items), "KEY_DUPLICATE")
        require(sum(len(i.spec.intervals) for i in expected.values())
                <= MAX_STREAM_WINDOWS, "WINDOW_REQUEST_BUDGET")
        for identity, point in items:
            if point is not None:
                self._validate_new(point, identity, generation)
        with self._observe("maxsim_stage", traceparent):
            self._check_collection()
            old = self._read(list(expected))
            inserted = []
            groups: dict[tuple[str, ...], list[str]] = {}
            membership = {}
            status = {}
            for identity, point in items:
                key = identity.spec.text_sha
                if key not in old:
                    if point is None and repair is not None:
                        point = repair(identity)
                        self._validate_new(point, identity, generation)
                    require(point is not None, "MISSING_MATRIX")
                    inserted.append(point)
                    membership[key] = [generation]
                    status[key] = "INSERTED"
                else:
                    payload = old[key].get("payload")
                    require(isinstance(payload, dict), "POINT_SCHEMA")
                    members = payload.get("generations")
                    require(isinstance(members, list) and members, "GENERATION_ROSTER")
                    verify_matrix(old[key], identity, members[0])
                    generations = sorted(set(members + [generation]))
                    require(len(generations) <= MAX_GENERATIONS, "GENERATION_ROSTER")
                    membership[key] = generations
                    if generations != members:
                        groups.setdefault(tuple(generations), []).append(matrix_point_id(key))
                    status[key] = "REUSED"
            if inserted:
                self._completed("PUT", "/points?wait=true&ordering=strong", {"points": inserted})
            for generations_tuple, ids in groups.items():
                self._completed("POST", "/points/payload?wait=true&ordering=strong",
                                {"points": ids, "payload": {"generations": list(generations_tuple)}})
            observed = self._read(list(expected))
            require(set(observed) == set(expected), "MISSING_MATRIX")
            for key, identity in expected.items():
                verify_matrix(observed[key], identity, generation)
                require(observed[key]["payload"]["generations"] == membership[key],
                        "MEMBERSHIP_READBACK")
            return status

    @staticmethod
    def _validate_new(point, identity, generation):
        verify_matrix(point, identity, generation)
        require(point["payload"]["generations"] == [generation], "GENERATION_ROSTER")

    def verify_staged(self, expected, generation):
        """Read completed checkpoint matrices in bounded batches; report absent keys."""
        generation = checked_generation(generation)
        self._check_collection()
        missing = []
        for keys in _batches(expected, expected):
            rows = self._read(keys)
            for key in keys:
                if key not in rows:
                    missing.append(key)
                else:
                    verify_matrix(rows[key], expected[key], generation)
        return missing

    def _membership_rows(self, generation):
        offset = None
        offsets = set()
        while True:
            body = {
                "filter": {
                    "must": [{"key": "generations", "match": {"value": generation}}]
                },
                "limit": MAX_BATCH,
                "with_payload": True,
                "with_vector": False,
            }
            if offset is not None:
                body["offset"] = offset
            result = self._call("POST", "/points/scroll?consistency=all", body)
            require(
                isinstance(result, dict)
                and set(result) == {"points", "next_page_offset"}
                and isinstance(result["points"], list)
                and len(result["points"]) <= MAX_BATCH,
                "MEMBERSHIP_PAGE",
            )
            yield from result["points"]
            offset = result["next_page_offset"]
            if offset is None:
                return
            require(result["points"], "SCROLL_OFFSET")
            offset = checked_offset(offset)
            require(offset not in offsets, "SCROLL_OFFSET")
            offsets.add(offset)

    def members(self, expected, generation, *, traceparent=None):
        generation = checked_generation(generation)
        with self._observe("maxsim_members", traceparent):
            self._check_collection()
            return verify_membership(
                self._membership_rows(generation), expected, generation
            )

    def _selected(self, result, expected, limit):
        require(
            isinstance(result, dict)
            and isinstance(result.get("points"), list)
            and len(result["points"]) == min(limit, len(expected)),
            "RESULT_ROSTER",
        )
        hits = {}
        previous = math.inf
        for row in result["points"]:
            require(
                isinstance(row, dict) and isinstance(row.get("payload"), dict),
                "POINT_SCHEMA",
            )
            key = checked_key(row["payload"].get("text_sha"))
            require(
                key in expected
                and key not in hits
                and row.get("id") == matrix_point_id(key),
                "RESULT_ROSTER",
            )
            score = row.get("score")
            require(
                type(score) in (float, int)
                and math.isfinite(score)
                and score <= previous,
                "RESULT_ORDER",
            )
            require(row.get("vector") is None, "RESULT_SCHEMA")
            hits[key] = row
            previous = score
        return hits

    def _verify_batch(self, keys, selected, expected, generation, query):
        rows = self._read(keys)
        require(set(rows) == set(keys), "RESULT_ROSTER")
        verified = []
        for key in keys:
            row = rows[key]
            require(row.get("payload") == selected[key]["payload"], "READBACK_PAYLOAD")
            hit = verify_hit(
                {**row, "score": selected[key]["score"]},
                expected[key],
                generation,
                query,
            )
            verified.append(hit)
        return verified

    def search(self, vector, expected, generation, *, limit=8, traceparent=None):
        """Exact backend ranking, verified selected matrices; no fresh-rank tie promise."""
        generation = checked_generation(generation)
        query = canonical(vector)
        require(
            type(limit) is int and 1 <= limit <= MAX_SEARCH_CANDIDATES,
            "RESULT_LIMIT_INVALID",
        )
        with self._observe("maxsim_search", traceparent):
            self.members(expected, generation, traceparent=traceparent)
            result = self._call(
                "POST",
                "/points/query?consistency=all",
                {
                    "query": [query],
                    "filter": {
                        "must": [{"key": "generations", "match": {"value": generation}}]
                    },
                    "limit": limit,
                    "params": {"exact": True, "quantization": {"ignore": True}},
                    "with_payload": True,
                    "with_vector": False,
                },
            )
            selected = self._selected(result, expected, limit)
            candidates = []
            for keys in _batches(selected, expected):
                candidates.extend(
                    self._verify_batch(keys, selected, expected, generation, query)
                )
            return {
                "generation": generation,
                "evidence_status": "UNADJUDICATED",
                "candidates": candidates,
            }
