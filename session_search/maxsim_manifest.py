"""Private expected MaxSim matrix identities, never a READY receipt."""

import os
from pathlib import Path
import stat

from .local_semantic import RECIPE, require
from .accepted_membership import CURRENTNESS
from .qdrant_index import checked_key
from .maxsim_matrix import DocumentSpec, MatrixIdentity
from .semantic_generation import SCHEMA as SOURCE_SCHEMA, _digest, locked_generation
from .semantic_operator import (
    _existing_private_dir,
    _private_dir,
    _publish_immutable_record,
    _refresh_lock,
)
from .strict_json import StrictJsonError, loads_strict
from .user2_windows import WINDOW_RECIPE

SCHEMA = "theseus.session-search-maxsim-encoded-roster.v1"
MAX_DOCUMENTS = 150_000
MAX_BYTES = 32 * 1024 * 1024


def generation_id(plan):
    return _generation_id(plan.receipt())


def _generation_id(source):
    return _digest({"schema": SCHEMA, "recipe": WINDOW_RECIPE, "source": source})


def create_manifest(plan, identities):
    return _create_manifest(plan.receipt(), plan.keys, identities)


def _create_manifest(source, keys, identities):
    require(len(keys) <= MAX_DOCUMENTS, "MANIFEST_DOCUMENT_BUDGET")
    require(set(identities) == set(keys), "MANIFEST_ROSTER")
    rows = []
    for key in keys:
        identity = identities[key]
        require(
            isinstance(identity, MatrixIdentity) and identity.spec.text_sha == key,
            "MANIFEST_IDENTITY",
        )
        rows.append(
            {
                "text_sha": key,
                "token_count": identity.spec.token_count,
                "matrix_sha": identity.matrix_sha,
            }
        )
    body = {
        "schema": SCHEMA,
        "status": "ENCODED_ROSTER",
        "recipe": WINDOW_RECIPE,
        "source": source,
        "generation": _generation_id(source),
        "rows": rows,
    }
    return {**body, "manifest_sha": _digest(body)}


def validate_manifest(plan, doc):
    return _validate_manifest(plan.receipt(), plan.keys, doc)


def _validate_manifest(source, keys, doc):
    require(
        isinstance(doc, dict) and isinstance(doc.get("rows"), list), "MANIFEST_SCHEMA"
    )
    rows = doc["rows"]
    require(len(rows) == len(keys) <= MAX_DOCUMENTS, "MANIFEST_ROSTER")
    identities = {}
    for key, row in zip(keys, rows, strict=True):
        require(
            isinstance(row, dict)
            and set(row) == {"text_sha", "token_count", "matrix_sha"}
            and row["text_sha"] == key,
            "MANIFEST_ROSTER",
        )
        identities[key] = MatrixIdentity(
            DocumentSpec(key, row["token_count"]), row["matrix_sha"]
        )
    require(_create_manifest(source, keys, identities) == doc, "MANIFEST_MISMATCH")
    return identities


def validate_saved_manifest(doc, generation):
    """Validate historical private metadata, not a live source capture."""
    checked_key(generation)
    require(
        isinstance(doc, dict)
        and isinstance(doc.get("source"), dict)
        and isinstance(doc.get("rows"), list),
        "MANIFEST_SCHEMA",
    )
    source = doc["source"]
    rows = doc["rows"]
    require(
        len(rows) <= MAX_DOCUMENTS and all(isinstance(row, dict) for row in rows),
        "MANIFEST_ROSTER",
    )
    keys = [checked_key(row.get("text_sha")) for row in rows]
    validate_source_receipt(source, keys)
    require(_generation_id(source) == generation, "MANIFEST_GENERATION")
    return _validate_manifest(source, keys, doc)


def validate_source_receipt(source, keys):
    """Check a captured generation identity against its ordered content roster."""
    require(isinstance(source, dict), "MANIFEST_SOURCE")
    fields = {
        "schema",
        "status",
        "recipe",
        "generation",
        "accepted_set_sha256",
        "occurrence_sha256",
        "content_sha256",
        "occurrences",
        "distinct",
        "verification_level",
        "currentness",
    }
    require(
        set(source) == fields
        and source["schema"] == SOURCE_SCHEMA
        and source["status"] == "CAPTURED"
        and source["recipe"] == RECIPE
        and source["verification_level"] == "projection_consistency"
        and source["currentness"] == CURRENTNESS,
        "MANIFEST_SOURCE",
    )
    for key in (
        "generation",
        "accepted_set_sha256",
        "occurrence_sha256",
        "content_sha256",
    ):
        checked_key(source[key])
    require(
        type(source["distinct"]) is int
        and type(source["occurrences"]) is int
        and 0 <= source["distinct"] == len(keys) <= MAX_DOCUMENTS
        and source["occurrences"] >= len(keys),
        "MANIFEST_ROSTER",
    )
    keys = [checked_key(key) for key in keys]
    require(
        keys == sorted(set(keys)) and _digest(keys) == source["content_sha256"],
        "MANIFEST_ROSTER",
    )
    source_identity = {
        key: source[key]
        for key in (
            "schema",
            "recipe",
            "accepted_set_sha256",
            "occurrence_sha256",
            "content_sha256",
            "occurrences",
            "distinct",
        )
    }
    require(
        _digest(source_identity) == source["generation"],
        "MANIFEST_GENERATION",
    )


def _path(directory, plan):
    return Path(directory) / f"maxsim-encoded-{generation_id(plan)}.json"


def _read(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            require(
                stat.S_ISREG(info.st_mode)
                and info.st_uid == os.getuid()
                and not (info.st_mode & 0o077),
                "MANIFEST_NOT_PRIVATE",
            )
            raw = handle.read(MAX_BYTES + 1)
        require(len(raw) <= MAX_BYTES, "MANIFEST_FILE_BUDGET")
        return loads_strict(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, StrictJsonError):
        raise ValueError("MANIFEST_READ") from None


def read_manifest(directory, corpus, plan):
    """Read identities for the supplied captured plan, not a currentness proof."""
    directory = _existing_private_dir(directory, corpus)
    require(directory is not None, "MANIFEST_MISSING")
    return validate_manifest(plan, _read(_path(directory, plan)))


def publish_manifest(directory, corpus, plan, doc):
    """Publish only a complete expected roster bound to the unchanged source."""
    validate_manifest(plan, doc)
    directory = _private_dir(directory, corpus)
    with _refresh_lock(directory):
        with locked_generation(corpus, "maxsim-encoded-publish") as current:
            require(current == plan, "SOURCE_CHANGED")
            return _publish_immutable_record(
                directory, _path(directory, plan), doc, _read, max_bytes=MAX_BYTES
            )
