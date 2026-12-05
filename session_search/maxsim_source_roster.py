"""Private, generation-bound MaxSim source locators, not a live serving receipt."""

import hashlib
from contextlib import closing
from pathlib import Path


from .local_semantic import require
from .maxsim_operator import _ready_expected, _ready_record
from .maxsim_manifest import validate_saved_manifest
from .neon_materializer import _capture_locked_snapshot, _load_rows_for_sessions, _source_connection
from .semantic_generation import _digest, locked_generation
from .semantic_operator import _existing_private_dir, _refresh_lock
from .shard_bundle import _verified_bundle_rows

SCHEMA = "theseus.session-search-maxsim-source-roster.v1"


def _ready_shards(shards):
    require(isinstance(shards, list) and bool(shards), "SOURCE_ROSTER_SHARDS")
    seen = set()
    for shard in shards:
        require(isinstance(shard, dict) and shard.get("state") == "READY",
                "SOURCE_ROSTER_NOT_READY")
        for field in ("provider", "shard_id", "generation_id"):
            value = shard.get(field)
            require(isinstance(value, str) and bool(value), "SOURCE_ROSTER_SHARD_IDENTITY")
        shard_id = shard["shard_id"]
        require(shard_id not in seen, "SOURCE_ROSTER_DUPLICATE_SHARD")
        seen.add(shard_id)
    return sorted(shards, key=lambda shard: shard["shard_id"])


def _source_rows(corpus, accepted_set_sha256, shard):
    manifest, _, messages, _ = _capture_locked_snapshot(
        Path(corpus), provider=shard["provider"], shard_id=shard["shard_id"],
        verification=None,
    )
    require(manifest["generation_id"] == shard["generation_id"],
            "SOURCE_ROSTER_STALE_GENERATION")
    require(manifest["accepted_set_sha256"] == accepted_set_sha256,
            "SOURCE_ROSTER_ACCEPTED_SET")
    return manifest, messages


def _locators(manifest, messages):
    for sid, ordinal, mid, _role, search_class, _created, text in messages:
        if search_class not in ("dialogue", "evidence") or not text.strip():
            continue
        yield {
            "shard_id": manifest["shard_id"],
            "generation_id": manifest["generation_id"],
            "session_id": sid,
            "message_id": mid,
            "ordinal": ordinal,
            "text_sha": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }


def _eligible(row):
    return row[4] in ("dialogue", "evidence") and bool(row[6].strip())


def _cohort_rows(corpus):
    with closing(_source_connection(Path(corpus))) as db:
        session_ids = tuple(row[0] for row in db.execute("SELECT session_id FROM sessions ORDER BY session_id"))
        if not session_ids:
            return set()
        _, rows = _load_rows_for_sessions(db, session_ids)
        return {row for row in rows if _eligible(row)}


def build_source_roster(corpus, receipt_dir, ready_shards, *, neon_bundles=None):
    """Use one locked source snapshot and the existing verified MaxSim READY pair.

    The caller supplies an independently verified READY Neon catalog for the
    selected corpus. This function checks exact materializer generation identity
    and complete semantic occurrence coverage, not live service readiness.
    A bounded cohort may use existing verified Neon source bundles:
    every indexed row must match a row in the exact READY generation. It returns private locators only; no upload or publication.
    """
    shards = _ready_shards(ready_shards)
    directory = _existing_private_dir(receipt_dir, corpus)
    require(directory is not None, "SOURCE_ROSTER_MAXSIM_READY")
    by_text_sha: dict[str, list[dict]] = {}
    seen = set()
    bindings = []
    if neon_bundles is not None:
        require(set(neon_bundles) == {s["shard_id"] for s in shards},
                "SOURCE_ROSTER_BUNDLE_SET")
    with _refresh_lock(directory), locked_generation(corpus, "maxsim-source-roster") as plan:
        expected, maxsim_generation = _ready_expected(directory, plan)
        selected = _cohort_rows(corpus) if neon_bundles is not None else None
        for shard in shards:
            if neon_bundles is None:
                manifest, messages = _source_rows(corpus, plan.accepted_set_sha256, shard)
            else:
                manifest, _, messages = _verified_bundle_rows(Path(neon_bundles[shard["shard_id"]]))
                require(all(manifest[field] == shard[field] for field in
                            ("provider", "shard_id", "generation_id")), "SOURCE_ROSTER_STALE_GENERATION")
                messages = [row for row in messages if selected is not None and row in selected]
                if not messages:
                    continue
            bindings.append({
                field: manifest[field] for field in (
                    "provider", "shard_id", "generation_id", "source_manifest_sha256",
                )
            })
            for locator in _locators(manifest, messages):
                identity = (locator["session_id"], locator["message_id"])
                require(identity not in seen, "SOURCE_ROSTER_DUPLICATE_OCCURRENCE")
                seen.add(identity)
                key = locator["text_sha"]
                require(key in expected, "SOURCE_ROSTER_UNKNOWN_CONTENT")
                by_text_sha.setdefault(key, []).append(locator)
        require(bool(bindings) and set(by_text_sha) == set(expected) and len(seen) == plan.occurrences,
                "SOURCE_ROSTER_INCOMPLETE")
        body = {
            "schema": SCHEMA,
            "status": "BOUND",
            "maxsim_generation": maxsim_generation,
            "accepted_set_sha256": plan.accepted_set_sha256,
            "neon_shards": bindings,
            "occurrence_count": len(seen),
            "by_text_sha": by_text_sha,
        }
        return {**body, "roster_sha256": _digest(body)}


def validate_candidate_binding(manifest, ready, roster):
    """Validate the qualified artifact contract, not live source locators."""
    generation = manifest["generation"]
    expected = validate_saved_manifest(manifest, generation)
    require(ready == _ready_record(manifest), "READY_RECEIPT_MISMATCH")
    require(
        isinstance(roster, dict)
        and roster.get("schema") == SCHEMA
        and roster.get("status") == "BOUND"
        and roster.get("maxsim_generation") == generation
        and roster.get("accepted_set_sha256") == manifest["source"]["accepted_set_sha256"]
        and roster.get("roster_sha256") == _digest({
            key: value for key, value in roster.items() if key != "roster_sha256"
        }),
        "SOURCE_ROSTER_MISMATCH",
    )
    by_key = roster["by_text_sha"]
    require(
        set(by_key) == set(expected)
        and all(isinstance(rows, list) and rows for rows in by_key.values())
        and sum(map(len, by_key.values())) == roster["occurrence_count"]
        == manifest["source"]["occurrences"],
        "SOURCE_ROSTER_INCOMPLETE",
    )

    return expected
