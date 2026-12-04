"""Private expected MaxSim matrix identities, never a READY receipt."""

import os
from pathlib import Path
import stat

from .local_semantic import require
from .maxsim_matrix import DocumentSpec, MatrixIdentity
from .semantic_generation import _digest, locked_generation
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
    return _digest(
        {"schema": SCHEMA, "recipe": WINDOW_RECIPE, "source": plan.receipt()}
    )


def create_manifest(plan, identities):
    require(len(plan.keys) <= MAX_DOCUMENTS, "MANIFEST_DOCUMENT_BUDGET")
    require(set(identities) == set(plan.keys), "MANIFEST_ROSTER")
    rows = []
    for key in plan.keys:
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
        "source": plan.receipt(),
        "generation": generation_id(plan),
        "rows": rows,
    }
    return {**body, "manifest_sha": _digest(body)}


def validate_manifest(plan, doc):
    require(
        isinstance(doc, dict) and isinstance(doc.get("rows"), list), "MANIFEST_SCHEMA"
    )
    rows = doc["rows"]
    require(len(rows) == len(plan.keys) <= MAX_DOCUMENTS, "MANIFEST_ROSTER")
    identities = {}
    for key, row in zip(plan.keys, rows, strict=True):
        require(
            isinstance(row, dict)
            and set(row) == {"text_sha", "token_count", "matrix_sha"}
            and row["text_sha"] == key,
            "MANIFEST_ROSTER",
        )
        identities[key] = MatrixIdentity(
            DocumentSpec(key, row["token_count"]), row["matrix_sha"]
        )
    require(create_manifest(plan, identities) == doc, "MANIFEST_MISMATCH")
    return identities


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
