"""Stage a MaxSim generation from an explicitly bound source plan."""

from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
from collections import Counter
from pathlib import Path
import re

from .corpus_store import CorpusMutationLock
from .local_semantic import require
from .maxsim_manifest import (
    MAX_BYTES, MAX_DOCUMENTS, _path, _read, create_manifest, generation_id,
    validate_source_receipt,
)
from .maxsim_operator import (
    _exists, _load_expected, _merge_known, _pairs, _previous_expected,
    _ready_path, _ready_record, _stage_batched, _stage_resumable,
)
from .qdrant_index import checked_key
from .neon_materializer import _capture_locked_snapshot, _source_connection
from .semantic_generation import _capture_generation_locked, _digest, _initialized_paths, capture_generation
from .semantic_operator import _private_dir, _publish_immutable_record, _refresh_lock
from .shard_allocation import allocate_sessions, load_session_rows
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


def _projection_identity(manifest):
    # All fields other than global accepted-set binding and bundle container
    # metadata must agree. In particular, keep the full projection digest,
    # materializer contract, source adapters and exact shard identity.
    excluded = {"accepted_artifact_count", "accepted_set_sha256", "generation_id",
                "source_manifest_sha256", "schema", "files"}
    return {k: v for k, v in manifest.items() if k not in excluded}


def prepare_plan_from_corpus(corpus_root, ready_shards, bundles):
    """Qualify the complete current corpus against exact READY bundle pins.

    Historic immutable bundles may be reused only when their full materialized
    projection equals the verified current projection. Hold the cooperating
    source writer boundary through capture, allocation and all comparisons.
    The caller still owns trusted custody and independent live READY checks.
    """
    paths = _initialized_paths(corpus_root)
    with CorpusMutationLock(paths, "maxsim-cloud-all-source-plan"):
        plan = _capture_generation_locked(paths)
        with closing(_source_connection(Path(corpus_root))) as con:
            allocation = allocate_sessions(load_session_rows(con))
        expected = {(row["shard_id"], row["provider"]) for row in allocation["shards"]}
        require(isinstance(ready_shards, list)
                and {(_pin(row)["shard_id"], _pin(row)["provider"]) for row in ready_shards}
                == expected, "CLOUD_PLAN_CATALOG")

        def current_manifest(pin):
            manifest, _, _, _ = _capture_locked_snapshot(
                Path(corpus_root), provider=pin["provider"], shard_id=pin["shard_id"],
                verification=None,
            )
            return manifest

        return _prepare_plan(plan, ready_shards, bundles, current_manifest=current_manifest)


def prepare_plan(plan, ready_shards, bundles):
    """Export a metadata-only plan from the trusted capture and verified bundles.

    Caller owns independent source/corpus verification and READY observations.
    This entrypoint does not admit a different accepted-set binding.
    """
    return _prepare_plan(plan, ready_shards, bundles)


def _prepare_plan(plan, ready_shards, bundles, *, current_manifest=None):
    require(isinstance(ready_shards, list) and bool(ready_shards), "CLOUD_PLAN_SHARDS")
    require(all(isinstance(s, dict) and s.get("state") == "READY" for s in ready_shards),
            "CLOUD_PLAN_SHARDS")
    pins = sorted((_pin(s) for s in ready_shards), key=lambda s: s["shard_id"])
    names = {p["shard_id"] for p in pins}
    require(len(names) == len(pins) and names == set(bundles), "CLOUD_PLAN_SHARDS")
    validate_source_receipt(plan.receipt(), plan.keys)
    assigned: set[str] = set()
    occurrences = set()
    shards = []
    for pin in pins:
        manifest, sessions, messages = _verified_bundle_rows(Path(bundles[pin["shard_id"]]))
        require(_pin(manifest) == pin, "CLOUD_PLAN_SOURCE")
        if current_manifest is None:
            require(manifest["accepted_set_sha256"] == plan.receipt()["accepted_set_sha256"],
                    "CLOUD_PLAN_SOURCE")
        else:
            current = current_manifest(pin)
            require(current["accepted_set_sha256"] == plan.receipt()["accepted_set_sha256"],
                    "CLOUD_PLAN_SOURCE")
            require(_projection_identity(manifest) == _projection_identity(current),
                    "CLOUD_PLAN_PROJECTION")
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
    require(list(pins) == sorted(pins), "CLOUD_PLAN_SHARDS")
    require(isinstance(doc["source"], dict), "CLOUD_PLAN_SOURCE")
    plan = BoundPlan(dict(doc["source"]), tuple(sorted(assigned)))
    validate_source_receipt(plan.source, plan.keys)
    require(generation_id(plan) == doc["generation"], "CLOUD_PLAN_GENERATION")
    return plan, pins, assigned


def compare_plans(target_doc, target_sha, previous_doc, previous_sha):
    """Compare two independently qualified plan identities, without backend I/O.

    Shared keys are prospective reuse candidates, not live matrix proof.
    A same-generation change in source bindings cannot be staged over the
    immutable generation's existing plan/checkpoint names.
    """
    target, target_pins, target_assigned = validate_plan(target_doc, target_sha)
    previous, previous_pins, previous_assigned = validate_plan(previous_doc, previous_sha)
    unchanged = target_doc == previous_doc
    require(unchanged or target_doc["generation"] != previous_doc["generation"],
            "CLOUD_DELTA_GENERATION_CONFLICT")
    old_keys, new_keys = set(previous.keys), set(target.keys)
    shared = old_keys & new_keys
    common_pins = set(previous_pins) & set(target_pins)
    changed_pins = sum(previous_pins[name] != target_pins[name] for name in common_pins)
    return {
        "status": "UNCHANGED_PLAN" if unchanged else "REFRESH_REQUIRED",
        "verification_level": "plan_metadata_only",
        "previous_distinct": len(old_keys),
        "target_distinct": len(new_keys),
        "shared": len(shared),
        "new": len(new_keys - old_keys),
        "retired": len(old_keys - new_keys),
        "occurrence_delta": target.source["occurrences"] - previous.source["occurrences"],
        "occurrence_changed": target.source["occurrence_sha256"] != previous.source["occurrence_sha256"],
        "accepted_set_changed": target.source["accepted_set_sha256"] != previous.source["accepted_set_sha256"],
        "shards_added": len(set(target_pins) - set(previous_pins)),
        "shards_removed": len(set(previous_pins) - set(target_pins)),
        "shards_changed": changed_pins,
        "shards_unchanged": len(common_pins) - changed_pins,
        "shared_reassigned": sum(target_assigned[key] != previous_assigned[key] for key in shared),
    }


class _LocalPlanReader:
    """Immutable original texts assigned to one exact approved shard."""

    def __init__(self, pin, texts: dict[str, str]):
        self.pin = {k: pin[k] for k in ("shard_id", "generation_id", "provider")}
        self._texts = texts

    def read(self, keys):
        require(isinstance(keys, (list, tuple)) and 1 <= len(keys) <= 50
                and all(isinstance(k, str) and k in self._texts for k in keys)
                and len(set(keys)) == len(keys), "LOCAL_SOURCE_KEYS")
        return {key: self._texts[key] for key in keys}


def local_plan_readers(plan, pins, assigned, corpus):
    """Capture a verified accepted local snapshot matching the trusted plan.

    The canonical occurrence receipt and complete key roster must agree.
    Each reader is limited to the approved plan's shard assignment. This
    chooses a source transport only; it confers no writer or serving authority.
    """
    snapshot = capture_generation(Path(corpus))
    require(snapshot.receipt() == plan.receipt()
            and snapshot.keys == plan.keys, "LOCAL_SOURCE_PLAN")
    grouped: dict[str, dict[str, str]] = {name: {} for name in pins}
    for key, text in zip(snapshot.keys, snapshot.texts, strict=True):
        grouped[assigned[key]][key] = text
    return {name: _LocalPlanReader(pin, grouped[name]) for name, pin in pins.items()}


def stage_from_neon(doc, expected_sha, readers, input_dir, receipt_dir, index, encoder,
                    *, previous_generation=None, max_batches=None, persist=None, reuse_expected=None):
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

    def read_many(keys):
        groups: dict[str, list[str]] = {}
        for key in keys:
            groups.setdefault(assigned[key], []).append(key)
        texts = {}
        for name, hashes in groups.items():
            for offset in range(0, len(hashes), 50):
                batch = hashes[offset:offset + 50]
                found = readers[name].read(batch)
                require(isinstance(found, dict) and set(found) == set(batch), "SOURCE_READBACK")
                texts.update(found)
        require(set(texts) == set(keys), "SOURCE_READBACK")
        return texts

    directory = _private_dir(receipt_dir, input_dir)
    with _refresh_lock(directory):
        known = _load_expected(directory, plan)
        if previous_generation is not None:
            _, previous = _previous_expected(directory, previous_generation)
            _merge_known(known, previous)
        if reuse_expected is not None:
            _merge_known(known, reuse_expected)
        if _exists(_path(directory, plan)):
            expected, encoded, reused = _stage_batched(
                generation_id(plan), _pairs(plan, read_text=read_text), index, encoder, known,
                read_text=read_text,
            )
        else:
            expected, encoded, reused = _stage_resumable(
                directory, plan, index, encoder, known, max_batches, read_text=read_text,
                persist=persist, read_many=read_many, stage=_stage_batched,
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
