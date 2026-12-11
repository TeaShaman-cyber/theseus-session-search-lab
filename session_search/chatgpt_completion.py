"""Resolve only source-proven completion of an observed streaming answer.

The accepted artifacts remain immutable observations. This plan changes only
the derived searchable message; it never changes the source occurrence digest.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import hashlib
import json
import math
import re
from typing import TYPE_CHECKING, Iterable, Mapping, TypeGuard

if TYPE_CHECKING:
    from .artifact import NormalizedArtifact, NormalizedMessage
    from .branch_routing import ProjectionRoute


@dataclass(frozen=True)
class CompletionObservation:
    node_id: str
    parent_id: str
    request_id: str | None
    turn_id: str | None
    merged_parts: tuple[str, ...] | None
    state: str | None
    legacy_object_digest: str | None


@dataclass(frozen=True)
class CompletionReplacement:
    message_id: str
    observed_digest: str
    completed_digest: str
    completed_text: str = field(repr=False)


def _nonempty_string(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value)


def _state(metadata: dict, source: dict) -> str | None:
    if "chatgpt_source_lifecycle" not in metadata:
        return None
    raw = metadata["chatgpt_source_lifecycle"]
    if not isinstance(raw, dict):
        return "UNQUALIFIED"
    if raw.get("channel") != "final" or raw.get("recipient") != "all":
        return "UNQUALIFIED"
    if raw.get("status") == "in_progress" and raw.get("end_turn") is False:
        if (source.get("is_complete") is None or source.get("is_complete") is False) and source.get("finish_details") is None:
            return "IN_PROGRESS"
    finish = source.get("finish_details")
    if (raw.get("status") == "finished_successfully" and raw.get("end_turn") is True
            and source.get("is_complete") is True and isinstance(finish, dict)
            and finish.get("type") == "stop"):
        return "COMPLETED"
    return "UNQUALIFIED"


def completion_observation(message: dict, source_digest: str) -> CompletionObservation | None:
    """Legacy children retain identity, but absent raw status is never proof."""
    meta = message.get("metadata")
    author = message.get("author")
    content = message.get("content")
    if not isinstance(meta, dict) or not isinstance(author, dict) or not isinstance(content, dict):
        return None
    if (author.get("role") != "assistant" or content.get("content_type") != "text"
            or meta.get("chatgpt_source_role") != "assistant"
            or meta.get("chatgpt_source_content_type") != "text"
            or meta.get("chatgpt_projection") is not None):
        return None
    parts = content.get("parts")
    if (not isinstance(parts, list) or len(parts) != 1
            or not _nonempty_string(parts[0])):
        return None
    node = meta.get("chatgpt_node_id")
    parent = meta.get("chatgpt_parent_node_id")
    source = meta.get("chatgpt_source_metadata")
    if not _nonempty_string(node) or not _nonempty_string(parent) or not isinstance(source, dict):
        return None
    request = source.get("request_id")
    turn = source.get("turn_id")
    state = _state(meta, source)
    if any(v is not None and not _nonempty_string(v) for v in (request, turn)):
        # A malformed explicit observation cannot prove a transition, but
        # must still participate in contradictory-state detection.
        if state is None:
            return None
        state = "UNQUALIFIED"
        request = request if _nonempty_string(request) else None
        turn = turn if _nonempty_string(turn) else None
    merged_parts = None
    roster = source.get("source_message_ids")
    if (source.get("is_merged_message") is True and isinstance(roster, list) and roster
            and all(_nonempty_string(v) for v in roster) and len(set(roster)) == len(roster)):
        merged_parts = tuple(roster)
    legacy_digest = source_digest if state is None else None
    if state == "IN_PROGRESS":
        # Match the entire retained legacy source object, not just its text.
        legacy = {**message, "metadata": {
            key: value for key, value in meta.items() if key != "chatgpt_source_lifecycle"
        }}
        legacy_digest = hashlib.sha256(json.dumps(
            legacy, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
    return CompletionObservation(node, parent, request, turn, merged_parts, state, legacy_digest)


@dataclass(frozen=True)
class BranchEvidence:
    path: tuple[str, ...]
    # Only hidden assistant continuation nodes with an explicit turn identity.
    continuation_nodes: frozenset[tuple[str, str, str]]


def branch_evidence(raw_pages: list[dict]) -> BranchEvidence | None:
    """Recover the exact branch path from already retained node/parent metadata.

    A missing or malformed chain grants no completion authority. Multimodal
    expansions may emit consecutive records for the same provider node.
    """
    path: list[str] = []
    previous_node = None
    previous_parent = None
    seen: set[str] = set()
    continuation: set[tuple[str, str, str]] = set()
    for page in raw_pages:
        for msg in page["messages"]:
            meta = msg.get("metadata")
            if not isinstance(meta, dict):
                return None
            node = meta.get("chatgpt_node_id")
            parent = meta.get("chatgpt_parent_node_id")
            if not _nonempty_string(node) or (parent is not None and not _nonempty_string(parent)):
                return None
            if node == previous_node:
                if parent != previous_parent:
                    return None
                continue
            if not path and parent is not None:
                path.append(parent)
                seen.add(parent)
            if (path and parent != path[-1]) or node in seen:
                return None
            path.append(node)
            seen.add(node)
            previous_node, previous_parent = node, parent
            source = meta.get("chatgpt_source_metadata")
            if (meta.get("chatgpt_source_role") == "assistant"
                    and meta.get("chatgpt_source_content_type") in ("thoughts", "reasoning_recap")
                    and isinstance(source, dict)):
                request, turn = source.get("request_id"), source.get("turn_id")
                if _nonempty_string(request) and _nonempty_string(turn):
                    continuation.add((node, request, turn))
    return BranchEvidence(tuple(path), frozenset(continuation))


@dataclass(frozen=True)
class _Witness:
    artifact: NormalizedArtifact
    message: NormalizedMessage
    observation: CompletionObservation
    path: tuple[str, ...]
    ancestor_count: int


def _key(artifact: NormalizedArtifact, route: ProjectionRoute, message: NormalizedMessage):
    obs = message.chatgpt_observation
    created = message.create_time
    if (obs is None or message.message_id is None or created is None or not math.isfinite(created)
            or not artifact.source_conversation_id
            or not re.fullmatch(r"[a-f0-9]{64}", artifact.source_export_sha256 or "")):
        return None
    return (route.projected_session_id, artifact.source_conversation_id,
            message.message_id, obs.node_id, created)


def _witness(artifact: NormalizedArtifact, message: NormalizedMessage,
             positions: Mapping[str, int]) -> _Witness | None:
    obs = message.chatgpt_observation
    branch = artifact.chatgpt_branch_evidence
    if obs is None or branch is None:
        return None
    pos = positions.get(obs.node_id)
    if pos is None or pos == 0 or branch.path[pos - 1] != obs.parent_id:
        return None
    return _Witness(artifact, message, obs, branch.path, pos)


def _same_ancestors(left: _Witness, right: _Witness) -> bool:
    return (left.ancestor_count == right.ancestor_count
            and left.path[:left.ancestor_count] == right.path[:right.ancestor_count])


def _ancestor_prefix(left: _Witness, right: _Witness) -> bool:
    return (left.ancestor_count < right.ancestor_count
            and left.path[:left.ancestor_count] == right.path[:left.ancestor_count])


def _strict_prefix(left, right) -> bool:
    return len(left) < len(right) and right[:len(left)] == left


def _compatible_completion(partial: _Witness, final: _Witness) -> bool:
    old, new = partial.observation, final.observation
    if (partial.artifact.source_export_sha256 == final.artifact.source_export_sha256
            or (old.request_id, old.turn_id) != (new.request_id, new.turn_id)
            or not _strict_prefix(partial.message.text, final.message.text)):
        return False
    if _same_ancestors(partial, final):
        return True
    # OpenAI can move a merged final answer forward along its own ongoing
    # turn. Both the graph path and ordered source-message roster must extend.
    return (bool(old.request_id) and bool(old.turn_id)
            and old.merged_parts is not None and new.merged_parts is not None
            and _ancestor_prefix(partial, final)
            and _strict_prefix(old.merged_parts, new.merged_parts)
            and final.artifact.chatgpt_branch_evidence is not None
            and all((node, new.request_id, new.turn_id)
                    in final.artifact.chatgpt_branch_evidence.continuation_nodes
                    for node in final.path[partial.ancestor_count:final.ancestor_count]))


def _same_snapshot_observation(candidate: _Witness, proof: _Witness) -> bool:
    a, b = candidate.observation, proof.observation
    return (candidate.artifact.source_export_sha256 == proof.artifact.source_export_sha256
            and candidate.message.canonical_message_sha256 == proof.message.canonical_message_sha256
            and _same_ancestors(candidate, proof)
            and a.legacy_object_digest is not None
            and a.legacy_object_digest == b.legacy_object_digest
            and (a.node_id, a.parent_id, a.request_id, a.turn_id, a.merged_parts)
            == (b.node_id, b.parent_id, b.request_id, b.turn_id, b.merged_parts)
            and a.state in (None, "IN_PROGRESS"))


def _resolve_group(group: list[_Witness]) -> list[tuple[str, CompletionReplacement]]:
    # One explicit version/state per snapshot. No contradictory proof may
    # authorize even a subset of the conflicts.
    states: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for w in group:
        if w.observation.state is not None:
            parent = w.artifact.source_export_sha256
            assert parent is not None  # admitted by _key
            states[parent].add(
                (w.message.canonical_message_sha256, w.observation.state)
            )
    if any(len(values) != 1 for values in states.values()):
        return []
    finals = [w for w in group if w.observation.state == "COMPLETED"]
    if len({w.message.canonical_message_sha256 for w in finals}) != 1:
        return []
    partials = [w for w in group if w.observation.state == "IN_PROGRESS"]
    replacements = []
    for proof in partials:
        final = next((w for w in finals if _compatible_completion(proof, w)), None)
        if final is None:
            continue
        for candidate in group:
            if _same_snapshot_observation(candidate, proof):
                message_id = candidate.message.message_id
                assert message_id is not None  # admitted by _key
                replacements.append((candidate.artifact.artifact_sha256, CompletionReplacement(
                    message_id,
                    candidate.message.canonical_message_sha256,
                    final.message.canonical_message_sha256,
                    final.message.text,
                )))
    return replacements


def plan_completion_replacements(artifacts: Iterable[NormalizedArtifact], routes: Mapping[str, ProjectionRoute]) -> dict[str, tuple[CompletionReplacement, ...]]:
    """Plan against the full selected artifact set, not replay insertion order."""
    official = tuple(a for a in artifacts if a.source_adapter == "chatgpt-export")
    keys = {
        key for a in official for m in a.messages
        if m.chatgpt_observation is not None and m.chatgpt_observation.state == "IN_PROGRESS"
        if (key := _key(a, routes[a.artifact_sha256], m)) is not None
    }
    if not keys:
        return {}
    groups: dict[tuple, list[_Witness]] = defaultdict(list)
    for a in official:
        branch = a.chatgpt_branch_evidence
        positions = {node: i for i, node in enumerate(branch.path)} if branch is not None else {}
        for m in a.messages:
            key = _key(a, routes[a.artifact_sha256], m)
            if key not in keys:
                continue
            w = _witness(a, m, positions)
            if w is not None:
                groups[key].append(w)
    result: dict[str, set[CompletionReplacement]] = defaultdict(set)
    for group in groups.values():
        for sha, replacement in _resolve_group(group):
            result[sha].add(replacement)
    return {
        sha: tuple(sorted(values, key=lambda v: (v.message_id, v.observed_digest, v.completed_digest)))
        for sha, values in result.items()
    }
