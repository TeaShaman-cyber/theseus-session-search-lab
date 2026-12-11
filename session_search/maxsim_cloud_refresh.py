"""Stage the same MaxSim generation from pinned Neon originals, without SQLite."""

from dataclasses import dataclass
import hashlib
import json
from collections import Counter
from pathlib import Path
import re

from .local_semantic import require
from .maxsim_manifest import (
    MAX_BYTES, MAX_DOCUMENTS, _path, _read, create_manifest, generation_id,
    validate_source_receipt,
)
from .maxsim_operator import (
    _exists, _load_expected, _merge_known, _pairs, _previous_expected,
    _ready_path, _ready_record, _stage, _stage_resumable,
)
from .qdrant_index import checked_key
from .semantic_generation import _digest
from .semantic_operator import _private_dir, _publish_immutable_record, _refresh_lock
from .shard_bundle import _verified_bundle_rows

SCHEMA = "theseus.session-search-maxsim-cloud-plan.v1"
PIN_FIELDS = ("provider", "shard_id", "generation_id", "source_manifest_sha256")
LOOKUP_MAX_OCCURRENCES = 256
LOOKUP_MAX_BYTES = 262144


@dataclass(frozen=True)
class BoundPlan:
    source: dict
    keys: tuple

    def receipt(self):
        return self.source


def _pin(row):
    require(isinstance(row, dict) and all(k in row for k in PIN_FIELDS), "CLOUD_PLAN_PIN")
    pin = {k: row[k] for k in PIN_FIELDS}
    for field in ("generation_id", "source_manifest_sha256"):
        checked_key(pin[field])
    require(isinstance(pin["provider"], str) and isinstance(pin["shard_id"], str)
            and re.fullmatch(r"[a-z0-9]+-[0-9]{4}", pin["shard_id"])
            and pin["shard_id"].startswith(pin["provider"] + "-"), "CLOUD_PLAN_PIN")
    return pin


def prepare_plan(plan, ready_shards, bundles):
    """Export a metadata-only plan from the trusted capture and verified bundles.

    Caller owns independent source/corpus verification and READY observations.
    """
    require(isinstance(ready_shards, list) and bool(ready_shards), "CLOUD_PLAN_SHARDS")
    require(all(isinstance(s, dict) and s.get("state") == "READY" for s in ready_shards),
            "CLOUD_PLAN_SHARDS")
    pins = sorted((_pin(s) for s in ready_shards), key=lambda s: s["shard_id"])
    names = {p["shard_id"] for p in pins}
    require(len(names) == len(pins) and names == set(bundles)
            and len({p["provider"] for p in pins}) == 1, "CLOUD_PLAN_SHARDS")
    validate_source_receipt(plan.receipt(), plan.keys)
    assigned: set[str] = set()
    occurrences = set()
    shards = []
    for pin in pins:
        manifest, sessions, messages = _verified_bundle_rows(Path(bundles[pin["shard_id"]]))
        require(_pin(manifest) == pin
                and manifest["accepted_set_sha256"] == plan.receipt()["accepted_set_sha256"],
                "CLOUD_PLAN_SOURCE")
        session_meta = {sid: (title, coverage) for sid, title, coverage, *_ in sessions}
        counts: Counter[str] = Counter()
        group_sizes: dict[str, int] = {}
        for sid, ordinal, mid, role, search_class, created, text in messages:
            if search_class not in ("dialogue", "evidence") or not text.strip():
                continue
            identity = (sid, mid)
            require(identity not in occurrences, "CLOUD_PLAN_OCCURRENCE")
            occurrences.add(identity)
            key = hashlib.sha256(text.encode("utf-8")).hexdigest()
            counts[key] += 1
            if key not in group_sizes:
                group_sizes[key] = len(json.dumps(
                    [{"text_sha": key, "text": text, "occurrences": []}],
                    ensure_ascii=False,
                ).encode("utf-8"))
            title, coverage = session_meta[sid]
            # Upper bound on the SQL JSONB group representation. Allow for
            # expanded float8 exponent notation and array separators.
            occurrence = {
                "shard_id": pin["shard_id"], "generation_id": pin["generation_id"],
                "session_id": sid, "message_id": mid, "ordinal": ordinal,
                "provider": pin["provider"], "session_title": title,
                "session_coverage": coverage, "role": role, "search_class": search_class,
                "create_time": None if created is None else "0" * 350,
            }
            group_sizes[key] += len(json.dumps(occurrence, ensure_ascii=False).encode("utf-8")) + 2
        keys = {key for key, count in counts.items()
                if count <= LOOKUP_MAX_OCCURRENCES and group_sizes[key] <= LOOKUP_MAX_BYTES}
        shards.append({**pin, "keys": sorted(keys - assigned)})
        assigned.update(keys)
    require(len(occurrences) == plan.receipt()["occurrences"], "CLOUD_PLAN_INCOMPLETE")
    require(assigned == set(plan.keys), "CLOUD_PLAN_LOOKUP_LIMIT")
    body = {"schema": SCHEMA, "source": plan.receipt(), "generation": generation_id(plan),
            "shards": shards}
    return {**body, "plan_sha256": _digest(body)}


def validate_plan(doc, expected_sha):
    require(isinstance(doc, dict)
            and set(doc) == {"schema", "source", "generation", "shards", "plan_sha256"}
            and doc["schema"] == SCHEMA, "CLOUD_PLAN_SCHEMA")
    checked_key(expected_sha)
    require(doc["plan_sha256"] == expected_sha
            and _digest({k: v for k, v in doc.items() if k != "plan_sha256"}) == expected_sha,
            "CLOUD_PLAN_DIGEST")
    require(isinstance(doc["shards"], list) and bool(doc["shards"]), "CLOUD_PLAN_SHARDS")
    pins = {}
    assigned: dict[str, str] = {}
    for shard in doc["shards"]:
        pin = _pin(shard)
        name = pin["shard_id"]
        require(set(shard) == {*PIN_FIELDS, "keys"} and name not in pins
                and isinstance(shard["keys"], list), "CLOUD_PLAN_SHARDS")
        keys = [checked_key(k) for k in shard["keys"]]
        require(keys == sorted(set(keys)) and not any(k in assigned for k in keys)
                and len(assigned) + len(keys) <= MAX_DOCUMENTS, "CLOUD_PLAN_ROSTER")
        assigned.update((key, name) for key in keys)
        pins[name] = pin
    require(list(pins) == sorted(pins) and len({p["provider"] for p in pins.values()}) == 1,
            "CLOUD_PLAN_SHARDS")
    require(isinstance(doc["source"], dict), "CLOUD_PLAN_SOURCE")
    plan = BoundPlan(dict(doc["source"]), tuple(sorted(assigned)))
    validate_source_receipt(plan.source, plan.keys)
    require(generation_id(plan) == doc["generation"], "CLOUD_PLAN_GENERATION")
    return plan, pins, assigned


def stage_from_neon(doc, expected_sha, readers, input_dir, receipt_dir, index, encoder,
                    *, previous_generation=None, max_batches=None, persist=None):
    """Use canonical checkpoints; never activate serving or claim source READY.

    The caller must provide durable private POSIX custody and one writer across
    runtimes. The trusted plan is separately bound to the current source.
    """
    require(max_batches is None or type(max_batches) is int and max_batches > 0, "STAGE_BATCH_LIMIT")
    plan, pins, assigned = validate_plan(doc, expected_sha)
    require(set(readers) == set(pins), "CLOUD_SOURCE_PIN")
    for name, pin in pins.items():
        expected = {k: pin[k] for k in ("shard_id", "generation_id", "provider")}
        require(readers[name].pin == expected, "CLOUD_SOURCE_PIN")

    def read_text(key):
        texts = readers[assigned[key]].read([key])
        require(isinstance(texts, dict) and set(texts) == {key}, "SOURCE_READBACK")
        return texts[key]

    directory = _private_dir(receipt_dir, input_dir)
    with _refresh_lock(directory):
        known = _load_expected(directory, plan)
        if previous_generation is not None:
            _, previous = _previous_expected(directory, previous_generation)
            _merge_known(known, previous)
        if _exists(_path(directory, plan)):
            expected, encoded, reused = _stage(
                generation_id(plan), _pairs(plan, read_text=read_text), index, encoder, known,
                read_text=read_text,
            )
        else:
            expected, encoded, reused = _stage_resumable(
                directory, plan, index, encoder, known, max_batches, read_text=read_text,
                persist=persist,
            )
        result = {"staged": len(expected), "distinct": len(plan.keys), "encoded": encoded,
                  "reused": reused, "occurrences": plan.source["occurrences"]}
        if len(expected) < len(plan.keys):
            return {"status": "BUILDING", **result}
        manifest = create_manifest(plan, expected)
        ready = _ready_path(directory, plan)
        if _exists(ready):
            require(_read(ready) == _ready_record(manifest), "READY_RECEIPT_MISMATCH")
        require(index.members(expected, manifest["generation"]) == len(expected), "MEMBERSHIP_MISMATCH")
        path = _path(directory, plan)
        _publish_immutable_record(directory, path, manifest, _read, max_bytes=MAX_BYTES)
        if persist is not None:
            persist(path.name, manifest)
        return {"status": "STAGED_VERIFIED", **result}
