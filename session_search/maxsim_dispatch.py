"""Owner-observed pre-dispatch gate; existing worker retains mutation authority."""
from datetime import datetime, timedelta, UTC
import hashlib
import re

from .local_semantic import require
from .maxsim_cloud_refresh import compare_plans
from .maxsim_neon_metadata import canonical_body


def _body_sha(doc):
    return hashlib.sha256(canonical_body(doc).encode("ascii")).hexdigest()


def _catalog(doc):
    return [{k: v for k, v in shard.items() if k != "keys"} | {"state": "READY"}
            for shard in doc["shards"]]


def _serving_matches(doc, serving):
    if not isinstance(serving, dict):
        return False
    return (
        serving.get("status") == "FOUND"
        and serving.get("coverage") == "COMPLETE_PROJECTION"
        and type(serving.get("indexed_distinct")) is int
        and serving["indexed_distinct"] == doc["source"]["distinct"]
        and serving.get("source_shards") == [
            {k: s[k] for k in ("shard_id", "generation_id")} for s in doc["shards"]
        ]
        and isinstance(serving.get("request_ref"), str)
        and re.fullmatch(r"[0-9a-f]{32}", serving["request_ref"]) is not None
    )


def dispatch_refresh(target, target_sha, previous, previous_sha, observation, launch,
                     *, max_batches, now=None):
    """Use a freshly collected, trusted owner observation, not an authorization.

    The caller must independently verify actual source and owner metadata and
    collect serving evidence. The worker must still claim the bound target.
    No target binding, writer release, scheduling or serving activation here.
    """
    require(type(max_batches) is int and max_batches > 0, "STAGE_BATCH_LIMIT")
    delta = compare_plans(target, target_sha, previous, previous_sha)
    require(isinstance(observation, dict), "DISPATCH_OBSERVATION")
    try:
        observed = datetime.fromisoformat(observation["observed_at"])
        age = (now if now is not None else datetime.now(UTC)) - observed
    except (KeyError, TypeError, ValueError):
        raise ValueError("DISPATCH_OBSERVATION_TIME") from None
    require(timedelta(0) <= age <= timedelta(minutes=5), "DISPATCH_OBSERVATION_TIME")
    require(observation.get("target_generation") == target["generation"]
            and observation.get("target_plan_body_sha256") == _body_sha(target)
            and observation.get("previous_generation") == previous["generation"]
            and observation.get("previous_plan_body_sha256") == _body_sha(previous)
            and observation.get("previous_ready_verified") is True,
            "DISPATCH_METADATA_BINDING")
    require(type(observation.get("writers")) is int and observation["writers"] == 0,
            "DISPATCH_WRITER_PRESENT")
    require(observation.get("catalog") == _catalog(target), "DISPATCH_CATALOG")
    if delta["status"] == "UNCHANGED_PLAN":
        require(_serving_matches(previous, observation.get("serving")), "DISPATCH_SERVING")
        return {"status": "NO_DISPATCH", "generation": target["generation"],
                "distinct": delta["target_distinct"], "reason": "UNCHANGED_READY_OBSERVED",
                "verification_level": "owner_observed_metadata_and_serving"}
    return launch(target["generation"], target_sha, previous["generation"], max_batches)
