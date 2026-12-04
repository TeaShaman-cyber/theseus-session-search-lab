"""Opt-in owner-local continuation of a verified semantic candidate roster."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path

from .accepted_membership import CURRENTNESS
from .corpus_store import CorpusMutationLock, CorpusPaths
from .embedding_service import checked_batch
from .local_semantic import RECIPE, require
from .qdrant_index import MAX_SEARCH_CANDIDATES
from .semantic_generation import _optional_byte_witness, capture_bound_generation
from .semantic_history import bind_links, read_rows, validate_rows
from .semantic_operator import (
    MAX_SEARCH_GROUP_BYTES,
    _bounded_source_groups,
    _existing_private_dir,
    _query_candidates,
    _refresh_lock,
    _require_ready,
)
from .session_read import read_session
from .strict_json import loads_strict

SCHEMA = "theseus.session-search-semantic-pages.v1"
SNAPSHOT_NAME = "semantic-search-pages.json"
PENDING_NAME = ".semantic-search-pages.pending"
TTL = 900
MAX_SNAPSHOT_BYTES = 2 * MAX_SEARCH_GROUP_BYTES
MAX_CAPTURE_OCCURRENCES = 512
HASH = re.compile(r"[0-9a-f]{64}")
CURSOR = re.compile(r"v1\.([0-9a-f]{64})\.([1-9][0-9]?)")


def _bytes(value):
    # Match the existing operator's serialized group budget, including Unicode escapes.
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _root_key(corpus):
    return _sha(str(Path(corpus).resolve(strict=True)).encode("utf-8"))


def _witness_key(witness):
    require(witness is not None, "SOURCE_WITNESS_UNAVAILABLE")
    return _sha(_bytes([str(witness[0]), witness[1], witness[2]]))


def _bounds(candidate_budget, page_size, max_occurrences, max_bytes):
    require(
        type(candidate_budget) is int
        and 1 <= candidate_budget <= MAX_SEARCH_CANDIDATES,
        "RESULT_LIMIT_INVALID",
    )
    require(type(page_size) is int and 1 <= page_size <= 10, "PAGE_SIZE_INVALID")
    require(
        type(max_occurrences) is int
        and 1 <= max_occurrences <= MAX_CAPTURE_OCCURRENCES,
        "OCCURRENCE_LIMIT_INVALID",
    )
    require(
        type(max_bytes) is int and 2 <= max_bytes <= MAX_SEARCH_GROUP_BYTES,
        "OUTPUT_LIMIT_INVALID",
    )


def _directory(corpus, directory):
    path = _existing_private_dir(directory, corpus)
    require(path is not None, "SNAPSHOT_DIR_MISSING")
    return path


def _layout(rows, page_size, max_occurrences, max_bytes):
    pages = []
    offset = 0
    while offset < len(rows):
        end, size, count = offset, 2, 0
        while end < len(rows) and end - offset < page_size:
            row = rows[end]
            extra = row["group_bytes"] + int(end > offset)
            occurrences = row["group"]["occurrence_count"]
            if size + extra > max_bytes or count + occurrences > max_occurrences:
                break
            size += extra
            count += occurrences
            end += 1
        pages.append([offset, end])
        if end == offset:
            break
        offset = end
    return pages


def _snapshot(
    corpus,
    generation,
    witness,
    query,
    groups,
    candidate_budget,
    page_size,
    max_occurrences,
    max_bytes,
    now,
):
    rows = []
    for group in groups:
        text = group["text"]
        rows.append(
            {
                "group": {k: v for k, v in group.items() if k != "text"},
                "text_chars": len(text),
                "text_sha256": _sha(text.encode("utf-8")),
                "group_bytes": len(_bytes(group)),
                "group_sha256": _sha(_bytes(group)),
            }
        )
    body = {
        "schema": SCHEMA,
        "recipe": RECIPE,
        "root": _root_key(corpus),
        "generation": generation,
        "witness": _witness_key(witness),
        "query_sha256": _sha(query.encode("utf-8")),
        "snapshot_id": _sha(os.urandom(32)),
        "created_at": now,
        "expires_at": now + TTL,
        "candidate_budget": candidate_budget,
        "page_size": page_size,
        "max_occurrences": max_occurrences,
        "max_bytes": max_bytes,
        "rows": rows,
        "pages": _layout(rows, page_size, max_occurrences, max_bytes),
    }
    return {**body, "sha256": _sha(_bytes(body))}


def _validate(corpus, doc):
    require(isinstance(doc, dict) and doc.get("schema") == SCHEMA, "SNAPSHOT_SCHEMA")
    require(
        doc.get("sha256")
        == _sha(_bytes({k: v for k, v in doc.items() if k != "sha256"})),
        "SNAPSHOT_INTEGRITY",
    )
    require(
        doc["root"] == _root_key(corpus) and doc["recipe"] == RECIPE,
        "SNAPSHOT_SOURCE_MISMATCH",
    )
    require(
        all(
            isinstance(doc[k], str) and HASH.fullmatch(doc[k])
            for k in ("generation", "witness", "query_sha256", "snapshot_id")
        ),
        "SNAPSHOT_SCHEMA",
    )
    require(
        type(doc["created_at"]) is int and doc["expires_at"] == doc["created_at"] + TTL,
        "SNAPSHOT_CLOCK",
    )
    _bounds(
        doc["candidate_budget"],
        doc["page_size"],
        doc["max_occurrences"],
        doc["max_bytes"],
    )
    # The file is an internally generated, same-owner local artifact, not an authorization token.
    rows = doc["rows"]
    require(
        isinstance(rows, list) and len(rows) <= doc["candidate_budget"],
        "SNAPSHOT_ROSTER",
    )
    require(
        sum(row["group"]["occurrence_count"] for row in rows) <= MAX_CAPTURE_OCCURRENCES
        and 2 + sum(row["group_bytes"] for row in rows) + max(0, len(rows) - 1)
        <= MAX_SEARCH_GROUP_BYTES,
        "SNAPSHOT_CAPTURE_BUDGET",
    )
    require(
        doc["pages"]
        == _layout(rows, doc["page_size"], doc["max_occurrences"], doc["max_bytes"]),
        "SNAPSHOT_LAYOUT",
    )
    mode = doc.get("source_mode", "strict")
    require(mode in ("strict", "historical"), "SNAPSHOT_SOURCE_MODE")
    if mode == "historical":
        validate_rows(rows)
    else:
        require(all("source_links" not in row for row in rows), "SNAPSHOT_SOURCE_MODE")
    return doc


def _load(corpus, path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and not (info.st_mode & 0o077),
            "SNAPSHOT_NOT_PRIVATE",
        )
        raw = handle.read(MAX_SNAPSHOT_BYTES + 1)
    require(len(raw) <= MAX_SNAPSHOT_BYTES, "SNAPSHOT_FILE_BUDGET")
    return _validate(corpus, loads_strict(raw.decode("utf-8")))


def _sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish(corpus, directory, doc):
    raw = _bytes(doc)
    require(len(raw) <= MAX_SNAPSHOT_BYTES, "SNAPSHOT_FILE_BUDGET")
    pending, path = directory / PENDING_NAME, directory / SNAPSHOT_NAME
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(pending, path)
        _sync(directory)
    finally:
        pending.unlink()
    require(_load(corpus, path) == doc, "SNAPSHOT_READBACK")


def _live(doc):
    now = int(time.time())
    require(doc["created_at"] <= now, "SNAPSHOT_CLOCK")
    require(now < doc["expires_at"], "SNAPSHOT_EXPIRED")


def _text(corpus, row):
    ref = row["group"]["representative"]
    length = row["text_chars"]
    require(
        type(length) is int and 0 < length <= MAX_SEARCH_GROUP_BYTES,
        "SNAPSHOT_TEXT_LENGTH",
    )
    parts: list[str] = []
    remaining = length
    page = read_session(
        corpus,
        ref["session_id"],
        start_ordinal=ref["ordinal"],
        limit=1,
        max_chars=min(100000, remaining),
    )
    while True:
        require(len(page["messages"]) == 1, "SOURCE_READBACK")
        msg = page["messages"][0]
        require(
            all(
                msg[k] == ref[k]
                for k in ("ordinal", "message_id", "role", "search_class")
            ),
            "SOURCE_READBACK",
        )
        text = msg["text"]
        require(0 < len(text) <= remaining, "SOURCE_READBACK")
        parts.append(text)
        remaining -= len(text)
        if msg["complete_message"]:
            break
        require(remaining > 0 and page["next_cursor"] is not None, "SOURCE_READBACK")
        page = read_session(
            corpus,
            ref["session_id"],
            cursor=page["next_cursor"],
            limit=1,
            max_chars=min(100000, remaining),
        )
    text = "".join(parts)
    require(
        remaining == 0 and _sha(text.encode("utf-8")) == row["text_sha256"],
        "SOURCE_READBACK",
    )
    return text


def _page(corpus, doc, cursor, *, verified_texts=None):
    _live(doc)
    offset = 0
    starts = {start: end for start, end in doc["pages"]}
    if cursor is not None:
        match = CURSOR.fullmatch(cursor) if isinstance(cursor, str) else None
        if match is None or match[1] != doc["sha256"]:
            raise ValueError("CURSOR_INVALID")
        offset = int(match[2])
        require(offset in starts, "CURSOR_INVALID")
    total = len(doc["rows"])
    end = starts[offset] if total else 0
    blocked = offset == end and offset < total
    historical = doc.get("source_mode") == "historical"
    rows = doc["rows"][offset:end]
    if verified_texts is not None:
        require(historical and len(verified_texts) == total, "HISTORICAL_GROUP_ROSTER")
        texts = verified_texts[offset:end]
    elif historical:
        texts = read_rows(CorpusPaths.from_root(Path(corpus)), rows)
    else:
        texts = [_text(corpus, row) for row in rows]
    groups = []
    for row, text in zip(rows, texts, strict=True):
        group = {**row["group"], "text": text}
        raw = _bytes(group)
        require(
            len(raw) == row["group_bytes"] and _sha(raw) == row["group_sha256"],
            "GROUP_CHANGED",
        )
        groups.append(group)
    used = len(_bytes(groups))
    require(
        used <= doc["max_bytes"]
        and len(groups) <= doc["page_size"]
        and sum(g["occurrence_count"] for g in groups) <= doc["max_occurrences"],
        "PAGE_BUDGET",
    )
    _live(doc)
    result = {
        "status": "BLOCKED_GROUP_BUDGET"
        if blocked
        else ("FOUND" if groups else "EMPTY_ROSTER"),
        "coverage": "BOUNDED_CANDIDATES_ONLY",
        "currentness": CURRENTNESS,
        "evidence_status": "UNADJUDICATED",
        "verification_level": "projection_consistency",
        "candidate_budget": doc["candidate_budget"],
        "captured_count": total,
        "offset": offset,
        "returned": len(groups),
        "group_bytes": used,
        "groups": groups,
        "exhausted": end == total,
        "expires_at": doc["expires_at"],
        "next_cursor": None if blocked or end == total else f"v1.{doc['sha256']}.{end}",
    }
    if historical:
        result.update(
            evidence_scope="CAPTURED_ARTIFACT_READBACK",
            verification_level="selected_accepted_artifact_readback",
            projection_currentness="NOT_RECHECKED",
        )
    if blocked:
        ref = doc["rows"][offset]["group"]["representative"]
        result["blocked_reference"] = {
            k: ref[k] for k in ("session_id", "ordinal", "message_id")
        }
        if historical:
            result["blocked_reference_scope"] = "CAPTURED_PROJECTION"
    return result


def start_search(
    corpus,
    receipt_dir,
    index,
    execute,
    query,
    snapshot_dir,
    *,
    candidate_budget=20,
    page_size=5,
    max_occurrences=256,
    max_bytes=16384,
    source_mode="strict",
):
    """Capture one exact READY roster and publish a private cursor on success."""
    require(source_mode in ("strict", "historical"), "SNAPSHOT_SOURCE_MODE")
    _bounds(candidate_budget, page_size, max_occurrences, max_bytes)
    require(
        isinstance(query, str) and query.strip() and len(query) <= 8192, "QUERY_INVALID"
    )
    checked_batch({"recipe": RECIPE, "kind": "query", "texts": [query]})
    directory = _directory(corpus, snapshot_dir)
    receipts = _existing_private_dir(receipt_dir, corpus)
    require(receipts is not None, "READY_RECEIPT_MISSING")
    require(directory != receipts, "SNAPSHOT_RECEIPT_LOCATION")
    with _refresh_lock(directory), _refresh_lock(receipts):
        require(not os.path.lexists(directory / SNAPSHOT_NAME), "SNAPSHOT_EXISTS")
        require(not os.path.lexists(directory / PENDING_NAME), "SNAPSHOT_PENDING")
        plan, witness = capture_bound_generation(corpus)
        require(witness is not None, "SOURCE_WITNESS_UNAVAILABLE")
        _require_ready(receipts, plan, index)
        candidates = _query_candidates(index, execute, plan, query, candidate_budget)
        paths = CorpusPaths.from_root(Path(corpus))
        with CorpusMutationLock(paths, "semantic-pages-capture"):
            require(_optional_byte_witness(paths) == witness, "SOURCE_CHANGED")
            groups = _bounded_source_groups(
                corpus,
                plan,
                candidates,
                MAX_CAPTURE_OCCURRENCES,
                MAX_SEARCH_GROUP_BYTES,
            )
            require(len(groups) == len(candidates), "SNAPSHOT_CAPTURE_BUDGET")
            doc = _snapshot(
                corpus,
                plan.generation,
                witness,
                query,
                groups,
                candidate_budget,
                page_size,
                max_occurrences,
                max_bytes,
                int(time.time()),
            )
            verified_texts = None
            if source_mode == "historical":
                doc["source_mode"] = source_mode
                bind_links(paths, groups, doc["rows"], dict(witness[2]))
                verified_texts = read_rows(paths, doc["rows"])
                require(
                    verified_texts == [g["text"] for g in groups],
                    "HISTORICAL_TEXT_MISMATCH",
                )
                doc["sha256"] = _sha(
                    _bytes({k: v for k, v in doc.items() if k != "sha256"})
                )
            page = _page(corpus, doc, None, verified_texts=verified_texts)
            _publish(corpus, directory, doc)
            return page


def continue_search(corpus, snapshot_dir, cursor=None):
    """Continue captured source mode without encoder, index or reranking calls."""
    directory = _directory(corpus, snapshot_dir)
    with _refresh_lock(directory):
        doc = _load(corpus, directory / SNAPSHOT_NAME)
        _live(doc)
        paths = CorpusPaths.from_root(Path(corpus))
        with CorpusMutationLock(paths, "semantic-pages-read"):
            if doc.get("source_mode", "strict") == "strict":
                require(
                    _witness_key(_optional_byte_witness(paths)) == doc["witness"],
                    "STALE_SOURCE",
                )
            return _page(corpus, doc, cursor)


def close_search(corpus, snapshot_dir):
    """Explicitly remove a validated snapshot for this corpus, even after expiry."""
    directory = _directory(corpus, snapshot_dir)
    path = directory / SNAPSHOT_NAME
    with _refresh_lock(directory):
        _load(corpus, path)
        path.unlink()
        _sync(directory)
        require(not path.exists(), "SNAPSHOT_CLOSE_FAILED")
    return {"status": "CLOSED"}
