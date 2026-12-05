"""Publish qualified private generation metadata, never activate a router."""
from .local_semantic import require
from .maxsim_manifest import _path, _read
from .maxsim_operator import _ready_expected, _ready_path
from .maxsim_source_roster import validate_candidate_binding
from .semantic_generation import _digest, _stable_bytes, capture_bound_generation, locked_recheck_generation
from .semantic_operator import _existing_private_dir, _refresh_lock

MAX_BINDING_BYTES = 1048576
# Reserve headroom under the existing 4 MB response ceiling. No implicit pruning.
MAX_COLLECTION_BYTES = 2800000


def _check_locator_shape(roster):
    require(set(roster) == {"schema", "status", "maxsim_generation", "accepted_set_sha256",
                            "neon_shards", "occurrence_count", "by_text_sha", "roster_sha256"},
            "BINDING_ROSTER")
    shards = roster["neon_shards"]
    require(isinstance(shards, list) and bool(shards), "BINDING_SHARDS")
    identities = set()
    for shard in shards:
        require(isinstance(shard, dict) and set(shard) == {
            "provider", "shard_id", "generation_id", "source_manifest_sha256"
        } and all(isinstance(v, str) and v for v in shard.values()), "BINDING_SHARDS")
        identity = (shard["shard_id"], shard["generation_id"])
        require(identity not in identities, "BINDING_SHARDS")
        identities.add(identity)
    seen = set()
    for key, rows in roster["by_text_sha"].items():
        for row in rows:
            require(isinstance(row, dict) and set(row) == {
                "text_sha", "shard_id", "generation_id", "session_id", "message_id", "ordinal"
            } and row["text_sha"] == key and type(row["ordinal"]) is int and row["ordinal"] >= 0
                and all(isinstance(row[k], str) and row[k] for k in (
                    "shard_id", "generation_id", "session_id", "message_id"
                )), "BINDING_LOCATOR")
            require((row["shard_id"], row["generation_id"]) in identities, "BINDING_LOCATOR")
            occurrence = (row["session_id"], row["message_id"])
            require(occurrence not in seen, "BINDING_LOCATOR")
            seen.add(occurrence)


def _metadata(info):
    require(isinstance(info, dict) and isinstance(info.get("config"), dict), "BINDING_COLLECTION")
    value = info["config"].get("metadata")
    require(value is None or isinstance(value, dict), "BINDING_COLLECTION")
    return {} if value is None else value


def _publish(index, binding, key):
    before = index._call("GET", "", None)
    old = _metadata(before)
    if key in old:
        require(old[key] == binding, "BINDING_CONFLICT")
        return False
    wanted = {**old, key: binding}
    prospective = {**before, "config": {**before["config"], "metadata": wanted}}
    require(len(_stable_bytes(prospective)) <= MAX_COLLECTION_BYTES, "BINDING_COLLECTION_LIMIT")
    require(index._call("PATCH", "", {"metadata": {key: binding}}) is True,
            "BINDING_WRITE")
    observed = index._call("GET", "", None)
    require(_metadata(observed) == wanted, "BINDING_READBACK")
    require({k: v for k, v in observed["config"].items() if k != "metadata"} ==
            {k: v for k, v in before["config"].items() if k != "metadata"},
            "BINDING_COLLECTION_CHANGED")
    return True


def publish_binding(corpus, receipt_dir, index, binding_path):
    """Publish a trusted operator artifact under the shared refresh/source locks.

    Caller owns independent READY source roster qualification and serializes
    all collection writers through the canonical receipt directory.
    """
    binding = _read(binding_path)
    require(isinstance(binding, dict) and set(binding) == {"manifest", "ready", "roster"},
            "BINDING_SCHEMA")
    require(len(_stable_bytes(binding)) <= MAX_BINDING_BYTES, "BINDING_LIMIT")
    manifest, ready, roster = (binding[name] for name in ("manifest", "ready", "roster"))
    expected = validate_candidate_binding(manifest, ready, roster)
    _check_locator_shape(roster)
    directory = _existing_private_dir(receipt_dir, corpus)
    require(directory is not None, "READY_RECEIPT_MISSING")
    pin = _digest(binding)
    with _refresh_lock(directory):
        plan, witness = capture_bound_generation(corpus)
        current, generation = _ready_expected(directory, plan)
        require(current == expected and _read(_path(directory, plan)) == manifest
                and _read(_ready_path(directory, plan)) == ready, "BINDING_SOURCE_CHANGED")
        require(index.members(expected, generation) == len(expected), "MEMBERSHIP_MISMATCH")
        with locked_recheck_generation(corpus, plan, witness):
            created = _publish(index, binding, "theseus_binding_" + pin)
    return {"status": "PUBLISHED", "created": created, "binding_sha256": pin,
            "roster_sha256": roster["roster_sha256"], "distinct": len(expected),
            "occurrences": plan.occurrences, "currentness": plan.receipt()["currentness"]}
