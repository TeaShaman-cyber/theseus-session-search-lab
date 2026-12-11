from __future__ import annotations

import dataclasses
import hashlib
import json
import pathlib
import re
import zipfile

from .chatgpt_completion import BranchEvidence, CompletionObservation, branch_evidence, completion_observation

HIDDEN_TYPES = {"thoughts", "reasoning_recap", "model_editable_context"}
PAYLOAD_RE = re.compile(r"^optional/conversation(?:-messages)?-[^/]+\.bin$")
CANONICAL_MESSAGE_VERSION = "session-search-message-v1"


@dataclasses.dataclass(frozen=True)
class MessageSource:
    capture_sequence: int
    page_position: int
    member_name: str
    source_object_sha256: str


@dataclasses.dataclass(frozen=True)
class NormalizedMessage:
    message_id: str | None
    role: str
    content_type: str
    search_class: str
    create_time: float | None
    provider_order: int | None
    text: str
    canonical_message_sha256: str
    projection_source_canonical_sha256: str | None
    sources: tuple[MessageSource, ...]
    chatgpt_observation: CompletionObservation | None = None


@dataclasses.dataclass(frozen=True)
class NormalizedPage:
    capture_sequence: int
    member_name: str
    start_cursor: str | None
    end_cursor: str | None
    has_previous_page: bool
    has_next_page: bool
    message_count: int
    min_create_time: float | None
    max_create_time: float | None


@dataclasses.dataclass(frozen=True)
class NormalizedArtifact:
    source: pathlib.Path
    artifact_sha256: str
    size_bytes: int
    source_schema: str
    source_adapter: str
    source_export_sha256: str | None
    source_conversation_id: str | None
    branch_count: int | None
    session_id: str
    title: str
    coverage_state: str
    has_previous_page: bool
    has_next_page: bool
    pages: tuple[NormalizedPage, ...]
    messages: tuple[NormalizedMessage, ...]
    message_occurrences: int
    duplicate_message_occurrences: int
    chatgpt_branch_evidence: BranchEvidence | None = None


def _stable_json_bytes(obj: object) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256_json(obj: object) -> str:
    return hashlib.sha256(_stable_json_bytes(obj)).hexdigest()


def file_sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclasses.dataclass
class ArtifactReadBudget:
    """Opt-in per-operation limits for accepted-artifact readback.

    Counters charge logical compressed input and declared member bytes before
    each read (including repeated reads). They are not hard process RSS limits.
    Once reserved, work remains charged even if a member read fails.
    """

    remaining_bytes: int = 64 * 1024**2
    remaining_compressed_bytes: int = 64 * 1024**2
    max_compressed_bytes: int = 16 * 1024**2
    max_uncompressed_bytes: int = 32 * 1024**2
    max_member_bytes: int = 8 * 1024**2
    max_members: int = 1024
    max_artifacts: int = 100
    artifacts: int = dataclasses.field(default=0, init=False)
    read_bytes: int = dataclasses.field(default=0, init=False)

    def __post_init__(self) -> None:
        limits = (self.max_compressed_bytes, self.max_uncompressed_bytes,
                  self.max_member_bytes, self.max_members, self.max_artifacts)
        remaining = (self.remaining_bytes, self.remaining_compressed_bytes)
        if (any(type(n) is not int or n <= 0 for n in limits)
                or any(type(n) is not int or n < 0 for n in remaining)):
            raise ValueError("ARTIFACT_BUDGET_INVALID")

    def check_file(self, source: pathlib.Path) -> int:
        size = source.stat().st_size
        if not 0 < size <= self.max_compressed_bytes:
            raise ValueError("ARTIFACT_COMPRESSED_BUDGET")
        if self.artifacts >= self.max_artifacts:
            raise ValueError("ARTIFACT_COUNT_BUDGET")
        if size > self.remaining_compressed_bytes:
            raise ValueError("ARTIFACT_COMPRESSED_WORK_BUDGET")
        return size

    def admit(self, source: pathlib.Path) -> None:
        size = self.check_file(source)
        self.artifacts += 1
        self.remaining_compressed_bytes -= size

    def check_archive(self, zf: zipfile.ZipFile) -> None:
        members = zf.infolist()
        if len(members) > self.max_members:
            raise ValueError("ARTIFACT_MEMBER_COUNT")
        if len({member.filename for member in members}) != len(members):
            raise ValueError("ARTIFACT_DUPLICATE_MEMBER")
        if any(not 0 <= m.file_size <= self.max_member_bytes for m in members):
            raise ValueError("ARTIFACT_MEMBER_BUDGET")
        if sum(m.file_size for m in members) > self.max_uncompressed_bytes:
            raise ValueError("ARTIFACT_UNCOMPRESSED_BUDGET")
        if any(m.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
               for m in members):
            raise ValueError("ARTIFACT_COMPRESSION_UNSUPPORTED")

    def read(self, zf: zipfile.ZipFile, name: str) -> bytes:
        size = zf.getinfo(name).file_size
        if not 0 <= size <= self.max_member_bytes:
            raise ValueError("ARTIFACT_MEMBER_BUDGET")
        if size > self.remaining_bytes:
            raise ValueError("ARTIFACT_READ_BUDGET")
        self.remaining_bytes -= size
        self.read_bytes += size
        with zf.open(name) as handle:
            data = handle.read(size + 1)
        if len(data) != size:
            raise ValueError("ARTIFACT_MEMBER_SIZE_MISMATCH")
        return data


def _read_member(zf: zipfile.ZipFile, name: str, budget: ArtifactReadBudget | None) -> bytes:
    return zf.read(name) if budget is None else budget.read(zf, name)


def _check_manifest_roster(manifest: dict, budget: ArtifactReadBudget) -> None:
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, list) or len(files) > budget.max_members:
        raise ValueError("ARTIFACT_MANIFEST_ROSTER")
    if any(not isinstance(item, dict) or not isinstance(item.get("name"), str) for item in files):
        raise ValueError("ARTIFACT_MANIFEST_ROSTER")
    if len({item["name"] for item in files}) != len(files):
        raise ValueError("ARTIFACT_MANIFEST_ROSTER")


def safe_members(zf: zipfile.ZipFile) -> list[str]:
    names = zf.namelist()
    for name in names:
        p = pathlib.PurePosixPath(name)
        if p.is_absolute() or ".." in p.parts:
            raise ValueError(f"unsafe zip member: {name}")
    return names


def verify_manifest(zf: zipfile.ZipFile, manifest: dict, budget: ArtifactReadBudget | None = None) -> None:
    available = set(zf.namelist())
    for item in manifest.get("files", []):
        name = item.get("name")
        if not isinstance(name, str) or name not in available:
            raise ValueError(f"manifest member missing: {name}")
        data = _read_member(zf, name, budget)
        expected_size = item.get("bytes")
        expected_sha = item.get("sha256")
        if expected_size is not None and len(data) != int(expected_size):
            raise ValueError(f"size mismatch: {name}")
        if expected_sha and hashlib.sha256(data).hexdigest() != expected_sha:
            raise ValueError(f"sha256 mismatch: {name}")


def extract_text(content: dict) -> str:
    ctype = str(content.get("content_type") or "")
    if ctype == "text":
        parts = content.get("parts") or []
        return "\n".join(str(x) for x in parts if isinstance(x, (str, int, float)))
    if ctype == "code":
        return str(content.get("text") or "")
    if ctype == "tether_browsing_display":
        return str(content.get("text") or content.get("result") or "")
    return ""


def classify(role: str, content_type: str) -> str:
    if role == "system" or content_type in HIDDEN_TYPES:
        return "hidden"
    if role == "tool":
        return "evidence"
    if role in {"user", "assistant"} and content_type == "text":
        return "dialogue"
    return "trace"


def normalize_semantic_content(content: dict):
    ctype = str(content.get("content_type") or "unknown")
    if ctype == "text":
        return {"parts": content.get("parts") or []}
    if ctype == "code":
        return {"text": content.get("text") or ""}
    if ctype == "tether_browsing_display":
        return {"text": content.get("text"), "result": content.get("result")}
    return content


def canonical_message_object(message: dict) -> dict:
    author = message.get("author") or {}
    content = message.get("content") or {}
    return {
        "version": CANONICAL_MESSAGE_VERSION,
        "author_role": str(author.get("role") or "unknown"),
        "content_type": str(content.get("content_type") or "unknown"),
        "content": normalize_semantic_content(content),
    }


def _chatgpt_multimodal_text_projection(source_content: dict) -> dict:
    if source_content.get("content_type") != "multimodal_text":
        raise ValueError("BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: multimodal projection source type mismatch")
    parts = source_content.get("parts")
    if not isinstance(parts, list):
        raise ValueError("BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: multimodal projection source parts malformed")
    text_parts: list[object] = []
    for part in parts:
        if isinstance(part, (str, int, float)) and not isinstance(part, bool):
            text_parts.append(part)
            continue
        if isinstance(part, dict) and part.get("content_type") == "audio_transcription" and isinstance(part.get("text"), str):
            text_parts.append(part["text"])
    return {"content_type": "text", "parts": text_parts}


def _page_time_bounds(messages: list[dict]) -> tuple[float | None, float | None]:
    values = [float(m["create_time"]) for m in messages if isinstance(m.get("create_time"), (int, float))]
    return (min(values), max(values)) if values else (None, None)


def _load_payload_pages(zf: zipfile.ZipFile, manifest: dict, budget: ArtifactReadBudget | None = None) -> list[dict]:
    manifest_names = [item.get("name") for item in manifest.get("files", [])]
    payload_names = [name for name in manifest_names if isinstance(name, str) and PAYLOAD_RE.match(name)]
    if not payload_names:
        raise ValueError("no conversation payloads found")
    pages = []
    for capture_sequence, name in enumerate(payload_names):
        obj = json.loads(_read_member(zf, name, budget).decode("utf-8"))
        messages = obj.get("messages") or []
        if not isinstance(messages, list):
            raise ValueError(f"messages must be a list: {name}")
        page_info = obj.get("page_info") or {}
        min_time, max_time = _page_time_bounds(messages)
        pages.append(
            {
                "capture_sequence": capture_sequence,
                "member_name": name,
                "object": obj,
                "messages": messages,
                "page_info": page_info,
                "min_create_time": min_time,
                "max_create_time": max_time,
            }
        )
    return pages


def _chronology_key(page: dict) -> tuple[int, float, int]:
    min_time = page["min_create_time"]
    if min_time is None:
        return (1, 0.0, -int(page["capture_sequence"]))
    return (0, float(min_time), int(page["capture_sequence"]))


CHATGPT_CHILD_SCHEMA = "theseus.session-search.chatgpt-export-child.v1"
CHATGPT_ADAPTER = "chatgpt-export"


def _validated_chatgpt_child_provenance(manifest: dict, raw_pages: list[dict]) -> dict | None:
    schema = manifest.get("schema")
    adapter = manifest.get("source_adapter")
    if schema != CHATGPT_CHILD_SCHEMA and adapter != CHATGPT_ADAPTER:
        return None
    if schema != CHATGPT_CHILD_SCHEMA or adapter != CHATGPT_ADAPTER:
        raise ValueError(
            "BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: manifest schema/adapter provenance mismatch"
        )
    if len(raw_pages) != 1:
        raise ValueError(
            "BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: child payload cardinality mismatch"
        )
    payload = raw_pages[0].get("object")
    if not isinstance(payload, dict):
        raise ValueError(
            "BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: child payload malformed"
        )

    pairs = (
        ("session_id", "conversation_id", str),
        ("source_conversation_id", "chatgpt_source_conversation_id", str),
        ("branch_leaf_id", "chatgpt_selected_leaf_id", str),
        ("branch_count", "chatgpt_branch_count", int),
        ("selected_is_current", "chatgpt_selected_is_current", bool),
        ("snapshot_scope", "chatgpt_snapshot_scope", str),
    )
    validated: dict[str, object] = {}
    for manifest_key, payload_key, expected_type in pairs:
        manifest_value = manifest.get(manifest_key)
        payload_value = payload.get(payload_key)
        if expected_type is int:
            manifest_valid = (
                isinstance(manifest_value, int)
                and not isinstance(manifest_value, bool)
                and manifest_value > 0
            )
            payload_valid = (
                isinstance(payload_value, int)
                and not isinstance(payload_value, bool)
                and payload_value > 0
            )
        else:
            manifest_valid = isinstance(manifest_value, expected_type)
            payload_valid = isinstance(payload_value, expected_type)
        if expected_type is str:
            manifest_valid = manifest_valid and bool(manifest_value)
            payload_valid = payload_valid and bool(payload_value)
        if not manifest_valid or not payload_valid:
            raise ValueError(
                "BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: branch provenance missing or invalid: "
                f"{manifest_key}"
            )
        if manifest_value != payload_value:
            raise ValueError(
                "BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: branch provenance mismatch: "
                f"{manifest_key}"
            )
        validated[manifest_key] = payload_value
    return validated


def _normalize_session_pages(raw_pages: list[dict]) -> tuple[str, str, str, bool, bool, tuple[NormalizedPage, ...]]:
    session_ids = {
        str(page["object"].get("conversation_id"))
        for page in raw_pages
        if page["object"].get("conversation_id")
    }
    if not session_ids:
        raise ValueError("BLOCKED_UNRESOLVED_SESSION_ID: no stable conversation_id in artifact")
    if len(session_ids) != 1:
        raise ValueError("BLOCKED_MIXED_SESSION_ARTIFACT: multiple conversation_id values in artifact")
    session_id = next(iter(session_ids))

    detail: dict[str, object] = next(
        (
            page["object"]
            for page in raw_pages
            if str(page["object"].get("conversation_id") or "") == session_id
        ),
        {},
    )
    title = str(detail.get("title") or "")

    chronological_pages = sorted(raw_pages, key=_chronology_key)
    oldest = chronological_pages[0]
    newest = chronological_pages[-1]
    has_previous = bool((oldest["page_info"] or {}).get("has_previous_page"))
    has_next = bool((newest["page_info"] or {}).get("has_next_page"))
    coverage = "COMPLETE_EXPOSED_CONVERSATION" if not has_previous else "PARTIAL_SESSION_SLICE"

    normalized_pages = tuple(
        NormalizedPage(
            capture_sequence=int(page["capture_sequence"]),
            member_name=str(page["member_name"]),
            start_cursor=(page["page_info"] or {}).get("start_cursor"),
            end_cursor=(page["page_info"] or {}).get("end_cursor"),
            has_previous_page=bool((page["page_info"] or {}).get("has_previous_page")),
            has_next_page=bool((page["page_info"] or {}).get("has_next_page")),
            message_count=len(page["messages"]),
            min_create_time=page["min_create_time"],
            max_create_time=page["max_create_time"],
        )
        for page in raw_pages
    )
    return session_id, title, coverage, has_previous, has_next, normalized_pages


def _multimodal_trace_digests(raw_pages: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    trace_digests: dict[str, str] = {}
    trace_projection_digests: dict[str, str] = {}
    for page in raw_pages:
        for message in page["messages"]:
            metadata = message.get("metadata") if isinstance(message.get("metadata"), dict) else {}
            if metadata.get("chatgpt_projection") != "multimodal-trace":
                continue
            source_message_id = metadata.get("chatgpt_source_message_id")
            content = message.get("content") if isinstance(message.get("content"), dict) else {}
            source_content = content.get("source_content")
            source_role = metadata.get("chatgpt_source_role")
            if not isinstance(source_message_id, str) or not source_message_id or not isinstance(source_content, dict):
                raise ValueError("BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: malformed multimodal projection trace")
            digest = _sha256_json(canonical_message_object({"author": {"role": source_role}, "content": source_content}))
            projected_content = _chatgpt_multimodal_text_projection(source_content)
            projection_digest = _sha256_json(canonical_message_object({"author": {"role": source_role}, "content": projected_content}))
            previous = trace_digests.get(source_message_id)
            previous_projection = trace_projection_digests.get(source_message_id)
            if (previous is not None and previous != digest) or (previous_projection is not None and previous_projection != projection_digest):
                raise ValueError("BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: conflicting multimodal projection trace")
            trace_digests[source_message_id] = digest
            trace_projection_digests[source_message_id] = projection_digest
    return trace_digests, trace_projection_digests


def _resolve_multimodal_lineage(
    metadata: dict, content: dict, source_role: object,
    digest: str | None, expected_projection_digest: str | None,
) -> tuple[str, str | None]:
    embedded_source_content = metadata.get(
        "chatgpt_projection_source_content"
    )
    if embedded_source_content is not None:
        if not isinstance(embedded_source_content, dict):
            raise ValueError(
                "BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: multimodal projection lineage malformed"
            )
        embedded_digest = _sha256_json(
            canonical_message_object(
                {
                    "author": {"role": source_role},
                    "content": embedded_source_content,
                }
            )
        )
        embedded_projection = _chatgpt_multimodal_text_projection(
            embedded_source_content
        )
        embedded_projection_digest = _sha256_json(
            canonical_message_object(
                {
                    "author": {"role": source_role},
                    "content": embedded_projection,
                }
            )
        )
        if (digest is not None and digest != embedded_digest) or (
            expected_projection_digest is not None
            and expected_projection_digest != embedded_projection_digest
        ):
            raise ValueError(
                "BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: conflicting multimodal projection lineage"
            )
        digest = embedded_digest
        expected_projection_digest = embedded_projection_digest
    if digest is None:
        parts = content.get("parts")
        if not isinstance(parts, list) or any(
            not isinstance(part, (str, int, float)) or isinstance(part, bool)
            for part in parts
        ):
            raise ValueError("BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: multimodal projection lineage missing")
        source_content = {"content_type": "multimodal_text", "parts": parts}
        digest = _sha256_json(canonical_message_object({"author": {"role": source_role}, "content": source_content}))
        expected_projection_digest = _sha256_json(canonical_message_object({"author": {"role": source_role}, "content": content}))
    return digest, expected_projection_digest


def _multimodal_projection_digests(manifest: dict, raw_pages: list[dict]) -> dict[str, str]:
    projection_source_digests: dict[str, str] = {}
    if str(manifest.get("source_adapter") or "") != "chatgpt-export":
        return projection_source_digests
    trace_digests, trace_projection_digests = _multimodal_trace_digests(raw_pages)
    for page in raw_pages:
        for message in page["messages"]:
            metadata = message.get("metadata") if isinstance(message.get("metadata"), dict) else {}
            if metadata.get("chatgpt_projection") != "multimodal-text":
                continue
            raw_id = str(message.get("id") or "")
            if not raw_id:
                raise ValueError("BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: projected multimodal message id missing")
            content = message.get("content") if isinstance(message.get("content"), dict) else {}
            author = message.get("author") if isinstance(message.get("author"), dict) else {}
            source_role = metadata.get("chatgpt_source_role")
            if metadata.get("chatgpt_source_content_type") != "multimodal_text" or str(content.get("content_type") or "") != "text":
                raise ValueError("BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: multimodal projection lineage missing")
            projected_digest = _sha256_json(canonical_message_object(message))
            digest = trace_digests.get(raw_id)
            expected_projection_digest = trace_projection_digests.get(raw_id)
            digest, expected_projection_digest = _resolve_multimodal_lineage(
                metadata, content, source_role, digest, expected_projection_digest
            )
            if author.get("role") != source_role or projected_digest != expected_projection_digest:
                raise ValueError("BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: multimodal projection payload mismatch")
            previous_digest = projection_source_digests.get(raw_id)
            if previous_digest is not None and previous_digest != digest:
                raise ValueError(
                    "BLOCKED_UNSUPPORTED_CHATGPT_EXPORT: conflicting multimodal projection lineage"
                )
            projection_source_digests[raw_id] = digest
    return projection_source_digests


def _normalize_messages(raw_pages: list[dict], projection_source_digests: dict[str, str], *, chatgpt_child: bool = False) -> tuple[tuple[NormalizedMessage, ...], int, int]:
    canonical: dict[str, dict] = {}
    canonical_digests: dict[str, str] = {}
    observations: dict[str, CompletionObservation | None] = {}
    sources: dict[str, list[MessageSource]] = {}
    anonymous_counter = 0
    duplicate_occurrences = 0
    message_occurrences = 0

    for page in raw_pages:
        for position, message in enumerate(page["messages"]):
            message_occurrences += 1
            raw_id = str(message.get("id") or "")
            canonical_digest = _sha256_json(canonical_message_object(message))
            source_digest = _sha256_json(message)
            if raw_id:
                key = f"id:{raw_id}"
            else:
                key = f"anon:{anonymous_counter}"
                anonymous_counter += 1

            observation = completion_observation(message, source_digest) if chatgpt_child else None
            if key in canonical:
                duplicate_occurrences += 1
                if canonical_digests[key] != canonical_digest:
                    raise ValueError(f"conflicting duplicate message_id: {raw_id}")
                previous = observations.get(key)
                if previous != observation and any(
                    value is not None and value.state is not None
                    for value in (previous, observation)
                ):
                    raise ValueError("conflicting duplicate ChatGPT lifecycle observation")
            else:
                canonical[key] = message
                canonical_digests[key] = canonical_digest
                observations[key] = observation
            sources.setdefault(key, []).append(
                MessageSource(
                    capture_sequence=int(page["capture_sequence"]),
                    page_position=position,
                    member_name=str(page["member_name"]),
                    source_object_sha256=source_digest,
                )
            )

    def message_order(item: tuple[str, dict]) -> tuple[int, float, int, int]:
        key, message = item
        metadata = message.get("metadata") or {}
        explicit_order = metadata.get("session_search_order") if isinstance(metadata, dict) else None
        first_source = min((src.capture_sequence, src.page_position) for src in sources[key])
        if isinstance(explicit_order, int) and not isinstance(explicit_order, bool):
            return (0, float(explicit_order), first_source[0], first_source[1])
        create_time = message.get("create_time")
        if isinstance(create_time, (int, float)):
            return (1, float(create_time), first_source[0], first_source[1])
        return (2, 0.0, first_source[0], first_source[1])

    normalized_messages = []
    for key, message in sorted(canonical.items(), key=message_order):
        author = message.get("author") or {}
        content = message.get("content") or {}
        role = str(author.get("role") or "unknown")
        content_type = str(content.get("content_type") or "unknown")
        create_time = message.get("create_time")
        metadata = message.get("metadata")
        explicit_order = metadata.get("session_search_order") if isinstance(metadata, dict) else None
        normalized_messages.append(
            NormalizedMessage(
                message_id=(str(message.get("id")) if message.get("id") else None),
                role=role,
                content_type=content_type,
                search_class=classify(role, content_type),
                create_time=(float(create_time) if isinstance(create_time, (int, float)) else None),
                provider_order=(int(explicit_order) if isinstance(explicit_order, int) and not isinstance(explicit_order, bool) else None),
                text=extract_text(content),
                canonical_message_sha256=canonical_digests[key],
                projection_source_canonical_sha256=projection_source_digests.get(str(message.get("id") or "")),
                sources=tuple(sources[key]),
                chatgpt_observation=observations[key],
            )
        )
    return tuple(normalized_messages), message_occurrences, duplicate_occurrences


def normalize_artifact(source: pathlib.Path, *, read_budget: ArtifactReadBudget | None = None) -> NormalizedArtifact:
    source = pathlib.Path(source)
    if read_budget is not None:
        read_budget.admit(source)
    return _normalize_artifact(source, read_budget)


def _normalize_artifact(source: pathlib.Path, read_budget: ArtifactReadBudget | None) -> NormalizedArtifact:
    # The caller must reserve the operation before reading or hashing the source.
    with zipfile.ZipFile(source) as zf:
        if read_budget is not None:
            read_budget.check_archive(zf)
        safe_members(zf)
        manifest = json.loads(_read_member(zf, "manifest.json", read_budget))
        if read_budget is not None:
            _check_manifest_roster(manifest, read_budget)
        verify_manifest(zf, manifest, read_budget)
        raw_pages = _load_payload_pages(zf, manifest, read_budget)
        chatgpt_provenance = _validated_chatgpt_child_provenance(
            manifest, raw_pages
        )

    session_id, title, coverage, has_previous, has_next, normalized_pages = (
        _normalize_session_pages(raw_pages)
    )
    projection_source_digests = _multimodal_projection_digests(manifest, raw_pages)
    normalized_messages, message_occurrences, duplicate_occurrences = (
        _normalize_messages(raw_pages, projection_source_digests, chatgpt_child=chatgpt_provenance is not None)
    )

    return NormalizedArtifact(
        source=source,
        artifact_sha256=file_sha256(source),
        size_bytes=source.stat().st_size,
        source_schema=str(manifest.get("schema") or ""),
        source_adapter=(str(manifest.get("source_adapter") or "barn-doctor") if str(manifest.get("schema") or "").startswith("theseus.session-search.") else "barn-doctor"),
        source_export_sha256=(str(manifest.get("source_export_sha256")) if isinstance(manifest.get("source_export_sha256"), str) and manifest.get("source_export_sha256") else None),
        source_conversation_id=(
            str(chatgpt_provenance["source_conversation_id"])
            if chatgpt_provenance is not None
            else (str(manifest.get("source_conversation_id")) if isinstance(manifest.get("source_conversation_id"), str) and manifest.get("source_conversation_id") else None)
        ),
        branch_count=(
            int(chatgpt_provenance["branch_count"])
            if chatgpt_provenance is not None
            else (int(manifest.get("branch_count")) if isinstance(manifest.get("branch_count"), int) and not isinstance(manifest.get("branch_count"), bool) else None)
        ),
        session_id=session_id,
        title=title,
        coverage_state=coverage,
        has_previous_page=has_previous,
        has_next_page=has_next,
        pages=normalized_pages,
        messages=normalized_messages,
        message_occurrences=message_occurrences,
        duplicate_message_occurrences=duplicate_occurrences,
        chatgpt_branch_evidence=branch_evidence(raw_pages) if chatgpt_provenance is not None else None,
    )
