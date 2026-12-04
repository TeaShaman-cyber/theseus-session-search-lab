"""Bounded readback of selected original occurrences, not current projection equality."""

from collections import defaultdict
import hashlib
import re

from .artifact import ArtifactReadBudget
from .corpus_store import (
    _normalize_accepted_entry,
    _validate_accepted_entry,
    accepted_entry_digest,
    accepted_entry_path,
)
from .local_semantic import readonly, require
from .strict_json import loads_strict

HASH = re.compile(r"[0-9a-f]{64}")
LINK_FIELDS = {
    "artifact_sha256",
    "ledger_sha256",
    "canonical",
    "source_object_sha256",
    "member_name",
    "capture_sequence",
    "page_position",
    "size_bytes",
    "content_type",
}
MAX_LEDGER_BYTES = 65536
HISTORICAL_READ_BYTES = 512 * 1024**2
LINK_SQL = """
SELECT a.sha256 AS artifact_sha256,a.size_bytes,p.member_name,p.capture_sequence,
       ms.page_position,ms.source_object_sha256,m.canonical_message_sha256 AS canonical,
       m.role,m.content_type,m.search_class,m.text
FROM messages m JOIN message_sources ms ON ms.message_row_id=m.row_id
JOIN payload_pages p ON p.page_id=ms.page_id
JOIN artifacts a ON a.artifact_id=p.artifact_id
WHERE m.session_id=? AND m.ordinal=? AND m.message_id IS ?
AND ms.source_message_id IS m.message_id AND a.size_bytes BETWEEN 1 AND ?
ORDER BY a.size_bytes,a.sha256,p.capture_sequence,ms.page_position,p.member_name
LIMIT 1
"""


def _ref_key(ref):
    return ref["session_id"], ref["ordinal"], ref["message_id"]


def _check_link(link):
    require(
        isinstance(link, dict) and set(link) == LINK_FIELDS, "HISTORICAL_LINK_SCHEMA"
    )
    require(
        all(
            isinstance(link[k], str) and HASH.fullmatch(link[k])
            for k in (
                "artifact_sha256",
                "ledger_sha256",
                "canonical",
                "source_object_sha256",
            )
        ),
        "HISTORICAL_LINK_DIGEST",
    )
    require(
        all(
            type(link[k]) is int and link[k] >= 0
            for k in ("capture_sequence", "page_position")
        ),
        "HISTORICAL_LINK_POSITION",
    )
    require(
        type(link["size_bytes"]) is int and 0 < link["size_bytes"] <= 16 * 1024**2,
        "HISTORICAL_LINK_SIZE",
    )
    require(
        all(
            isinstance(link[k], str) and 0 < len(link[k]) <= 4096
            for k in ("member_name", "content_type")
        ),
        "HISTORICAL_LINK_SCHEMA",
    )


def validate_rows(rows):
    seen = set()
    for row in rows:
        refs, links = row["group"]["occurrences"], row.get("source_links")
        require(
            isinstance(refs, list)
            and bool(refs)
            and len(refs) == row["group"]["occurrence_count"]
            and isinstance(links, list)
            and len(links) == len(refs),
            "HISTORICAL_LINK_ROSTER",
        )
        for ref, link in zip(refs, links, strict=True):
            key = _ref_key(ref)
            require(key not in seen, "HISTORICAL_DUPLICATE_REFERENCE")
            seen.add(key)
            _check_link(link)


def bind_links(paths, groups, rows, ledger_digests):
    """Select links under caller's existing verified projection and mutation lock."""
    with readonly(paths.db) as db:
        for group, row in zip(groups, rows, strict=True):
            links = []
            for ref in group["occurrences"]:
                selected = db.execute(
                    LINK_SQL, (*_ref_key(ref), 16 * 1024**2)
                ).fetchone()
                require(selected is not None, "HISTORICAL_SOURCE_LINK_MISSING")
                link = dict(selected)
                require(
                    link.pop("text") == group["text"]
                    and link.pop("role") == ref["role"]
                    and link.pop("search_class") == ref["search_class"],
                    "HISTORICAL_PROJECTION_READBACK",
                )
                digest = link["artifact_sha256"]
                require(digest in ledger_digests, "HISTORICAL_UNACCEPTED_SOURCE")
                link["ledger_sha256"] = ledger_digests[digest]
                links.append(link)
            row["source_links"] = links
    validate_rows(rows)


def _accepted_artifact(paths, requests, budget):
    link = requests[0][3]
    digest = link["artifact_sha256"]
    with accepted_entry_path(paths, digest).open("rb") as handle:
        raw = handle.read(MAX_LEDGER_BYTES + 1)
    require(len(raw) <= MAX_LEDGER_BYTES, "HISTORICAL_LEDGER_BUDGET")
    entry = loads_strict(raw.decode("utf-8"))
    _validate_accepted_entry(entry)
    require(entry["artifact_sha256"] == digest, "HISTORICAL_LEDGER_CHANGED")
    entry_digest = accepted_entry_digest(entry)
    require(
        all(
            item[3]["ledger_sha256"] == entry_digest
            and item[3]["size_bytes"] == entry["size_bytes"]
            for item in requests
        ),
        "HISTORICAL_LEDGER_CHANGED",
    )
    return _normalize_accepted_entry(paths, digest, entry, read_budget=budget)


def _link_key(link):
    return (
        link["member_name"],
        link["capture_sequence"],
        link["page_position"],
        link["source_object_sha256"],
    )


def _matches(msg, ref, link):
    return (
        msg.message_id == ref["message_id"]
        and msg.role == ref["role"]
        and msg.search_class == ref["search_class"]
        and msg.content_type == link["content_type"]
        and msg.canonical_message_sha256 == link["canonical"]
    )


def _remember_text(texts, rows, index, text):
    if index in texts:
        require(texts[index] == text, "HISTORICAL_OCCURRENCE_TEXT_MISMATCH")
        return
    row = rows[index]
    require(
        len(text) == row["text_chars"]
        and hashlib.sha256(text.encode("utf-8")).hexdigest() == row["text_sha256"],
        "HISTORICAL_TEXT_MISMATCH",
    )
    texts[index] = text


def _extract(artifact, requests, rows, texts):
    wanted = defaultdict(list)
    for item in requests:
        wanted[_link_key(item[3])].append(item)
    found = set()
    for msg in artifact.messages:
        for source in msg.sources:
            key = (
                source.member_name,
                source.capture_sequence,
                source.page_position,
                source.source_object_sha256,
            )
            for index, occurrence, ref, link in wanted.get(key, ()):
                if not _matches(msg, ref, link):
                    continue
                require((index, occurrence) not in found, "HISTORICAL_AMBIGUOUS_LINK")
                found.add((index, occurrence))
                _remember_text(texts, rows, index, msg.text)
    require(len(found) == len(requests), "HISTORICAL_SOURCE_LINK_MISMATCH")


def read_rows(paths, rows):
    """Verify every selected occurrence, retaining one source text per group."""
    validate_rows(rows)
    by_artifact = defaultdict(list)
    for index, row in enumerate(rows):
        for occurrence, (ref, link) in enumerate(
            zip(row["group"]["occurrences"], row["source_links"], strict=True)
        ):
            by_artifact[link["artifact_sha256"]].append((index, occurrence, ref, link))
    budget = ArtifactReadBudget(remaining_bytes=HISTORICAL_READ_BYTES)
    texts: dict[int, str] = {}
    for requests in by_artifact.values():
        artifact = _accepted_artifact(paths, requests, budget)
        _extract(artifact, requests, rows, texts)
        del artifact
    require(len(texts) == len(rows), "HISTORICAL_GROUP_ROSTER")
    return [texts[index] for index in range(len(rows))]
