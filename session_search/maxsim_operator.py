"""Source-bound MaxSim operator; no service lifecycle or consumer activation."""

import hashlib
import json
import re
import uuid

from .local_semantic import require
from .qdrant_index import MAX_BATCH, MAX_SEARCH_CANDIDATES
from .maxsim_manifest import (
    MAX_BYTES,
    MAX_DOCUMENTS,
    _path,
    _read,
    create_manifest,
    generation_id,
    validate_manifest,
    validate_saved_manifest,
)
from .qdrant_index import checked_key
from .maxsim_matrix import DocumentSpec, MatrixIdentity, build_point
from .semantic_generation import _digest, capture_bound_generation, locked_recheck_generation
from .semantic_operator import (
    MAX_SEARCH_GROUP_BYTES,
    _bounded_source_groups,
    _existing_private_dir,
    _private_dir,
    _publish_immutable_record,
    _refresh_lock,
    _search_result,
)
from .user2_windows import MAX_STREAM_WINDOWS, WINDOW_RECIPE

MAX_QUERY_CHARS = 8192
STAGE_BATCH_SIZE = 64
CHECKPOINT_SCHEMA = "theseus.session-search-maxsim-stage.v1"
READY_SCHEMA = "theseus.session-search-maxsim-ready.v1"


def _ready_path(directory, plan):
    return directory / f"maxsim-ready-{generation_id(plan)}.json"


def _ready_record(doc):
    return {
        "schema": READY_SCHEMA,
        "status": "READY",
        "recipe": WINDOW_RECIPE,
        "generation": doc["generation"],
        "manifest_sha": doc["manifest_sha"],
        "verification_level": "projection_consistency",
        "evidence_status": "UNADJUDICATED",
    }


def _exists(path):
    return path.is_symlink() or path.exists()


def _load_expected(directory, plan):
    path = _path(directory, plan)
    if not _exists(path):
        require(not _exists(_ready_path(directory, plan)), "MANIFEST_MISSING")
        return {}
    return validate_manifest(plan, _read(path))


def _encode_point(key, text, generation, encoder, prior=None):
    require(isinstance(text, str) and hashlib.sha256(text.encode("utf-8")).hexdigest() == key,
            "SOURCE_READBACK")
    spec = DocumentSpec.from_text(encoder.tokenizer, text)
    require(spec.text_sha == key, "SOURCE_READBACK")
    recipe, windows = encoder.encode_window_stream(text)
    point, identity = build_point(spec, windows, generation, recipe=recipe)
    require(prior is None or prior == identity, "MATRIX_DIGEST")
    return point, identity


def _stage(generation, pairs, index, encoder, known, *, read_text=None):
    expected: dict[str, MatrixIdentity] = {}
    encoded = reused = 0
    for key, text in pairs:
        prior = known.get(key)
        if prior is not None:
            try:
                index.stage(prior, generation)
            except ValueError as exc:
                if str(exc) != "MISSING_MATRIX":
                    raise
            else:
                expected[key] = prior
                reused += 1
                continue
        if read_text is not None:
            text = read_text(key)
        point, identity = _encode_point(key, text, generation, encoder, prior)
        index.stage(identity, generation, point=point)
        del point
        encoded += 1
        expected[key] = identity
    return expected, encoded, reused


def _stage_batched(generation, pairs, index, encoder, known, *, read_text=None):
    """Bound Qdrant transport without changing the per-document encoder recipe."""
    expected: dict[str, MatrixIdentity] = {}
    pending: list[tuple[MatrixIdentity, dict | None]] = []
    pending_texts: dict[str, str | None] = {}
    encoded = reused = weight = 0

    def repair(identity):
        nonlocal encoded
        key = identity.spec.text_sha
        text = read_text(key) if read_text is not None else pending_texts[key]
        point, _ = _encode_point(key, text, generation, encoder, identity)
        encoded += 1
        return point

    def flush():
        nonlocal weight, reused
        if not pending:
            return
        before = encoded
        index.stage_batch(pending, generation, repair=repair)
        reused += sum(point is None for _, point in pending) - (encoded - before)
        expected.update((identity.spec.text_sha, identity) for identity, _ in pending)
        pending.clear()
        pending_texts.clear()
        weight = 0

    for key, text in pairs:
        identity = known.get(key)
        point = None
        if identity is None:
            if read_text is not None:
                text = read_text(key)
            point, identity = _encode_point(key, text, generation, encoder)
            encoded += 1
        count = len(identity.spec.intervals)
        if pending and (weight + count > MAX_STREAM_WINDOWS or len(pending) >= MAX_BATCH):
            flush()
        pending.append((identity, point))
        pending_texts[key] = text
        weight += count
    flush()
    return expected, encoded, reused


def _checkpoint_record(generation, start, identities):
    body = {
        "schema": CHECKPOINT_SCHEMA,
        "generation": generation,
        "start": start,
        "rows": [
            {"text_sha": key, "token_count": identity.spec.token_count,
             "matrix_sha": identity.matrix_sha}
            for key, identity in identities.items()
        ],
    }
    return {**body, "sha256": _digest(body)}


def _load_checkpoint(path, generation, start, keys):
    record = _read(path)
    require(isinstance(record, dict) and isinstance(record.get("rows"), list),
            "CHECKPOINT_SCHEMA")
    rows = record["rows"]
    require(len(rows) == len(keys), "CHECKPOINT_ROSTER")
    identities = {}
    for key, row in zip(keys, rows, strict=True):
        require(isinstance(row, dict) and set(row) == {"text_sha", "token_count", "matrix_sha"}
                and row["text_sha"] == key, "CHECKPOINT_ROSTER")
        identities[key] = MatrixIdentity(DocumentSpec(key, row["token_count"]), row["matrix_sha"])
    require(record == _checkpoint_record(generation, start, identities), "CHECKPOINT_MISMATCH")
    return identities


def _pairs(plan, start=0, end=None, *, read_text=None):
    keys = plan.keys[start:end]
    if read_text is not None:
        return ((key, None) for key in keys)
    return zip(keys, plan.texts[start:end], strict=True)


def _stage_resumable(directory, plan, index, encoder, known, max_batches, *, read_text=None, read_many=None, persist=None, stage=_stage):
    generation = generation_id(plan)
    expected = {}
    resumed = {}
    encoded = reused = batches = 0
    for start in range(0, len(plan.keys), STAGE_BATCH_SIZE):
        end = start + STAGE_BATCH_SIZE
        keys = plan.keys[start:end]
        path = directory / f"maxsim-stage-{generation}-{start}.json"
        if _exists(path):
            batch = _load_checkpoint(path, generation, start, keys)
            require(all(key not in known or known[key] == identity
                        for key, identity in batch.items()), "MATRIX_DIGEST")
            resumed.update(batch)
        else:
            if max_batches is not None and batches >= max_batches:
                break
            stage_read_text = read_text
            if read_many is not None:
                # Fetch only genuinely new identities in up to one shard-grouped
                # batch per source; a missing prior matrix still falls back to
                # its original single-key readback.
                missing_keys = [key for key in keys if key not in known]
                cached = None

                def stage_read_text(key, batch_keys=tuple(missing_keys)):
                    nonlocal cached
                    if cached is None:
                        cached = read_many(batch_keys)
                        require(isinstance(cached, dict) and set(cached) == set(batch_keys),
                                "SOURCE_READBACK")
                    return cached[key] if key in cached else read_text(key)

            batch, new, old = stage(
                generation, _pairs(plan, start, end, read_text=read_text), index, encoder, known,
                read_text=stage_read_text
            )
            record = _checkpoint_record(generation, start, batch)
            _publish_immutable_record(directory, path, record, _read, max_bytes=MAX_BYTES)
            if persist is not None:
                persist(path.name, record)
            encoded += new
            reused += old
            batches += 1
        expected.update(batch)
    if len(expected) == len(plan.keys) and resumed:
        missing = set(index.verify_staged(resumed, generation))
        require(missing.issubset(resumed), "CHECKPOINT_ROSTER")
        pairs = ((key, text) for key, text in _pairs(plan, read_text=read_text) if key in missing)
        _, new, old = stage(generation, pairs, index, encoder, resumed, read_text=read_text)
        encoded += new
        reused += old + len(resumed) - len(missing)
    return expected, encoded, reused


def _previous_expected(directory, generation):
    generation = checked_key(generation)
    prior_doc = _read(directory / f"maxsim-encoded-{generation}.json")
    previous = validate_saved_manifest(prior_doc, generation)
    require(
        _read(directory / f"maxsim-ready-{generation}.json") == _ready_record(prior_doc),
        "READY_RECEIPT_MISMATCH",
    )
    return prior_doc, previous


def _merge_known(known, previous):
    for key, identity in previous.items():
        require(key not in known or known[key] == identity, "MATRIX_DIGEST")
        known[key] = identity


def refresh(
    corpus, receipt_dir, index, encoder, *, previous_plan=None, previous_generation=None,
    provider=None, max_batches=None
):
    """Verify all matrices and publish only a complete unchanged source generation.

    The optional previous generation selects a complete saved private READY
    manifest, not provider payload. A previous captured plan may also be supplied. Completed batches have immutable private checkpoints. A crash may require
    re-encoding only the unfinished batch; no partial generation is READY.
    The same receipt directory must serialize all writers to this collection.
    """
    require(max_batches is None or type(max_batches) is int and max_batches > 0, "STAGE_BATCH_LIMIT")
    directory = _private_dir(receipt_dir, corpus)
    with _refresh_lock(directory):
        plan, witness = capture_bound_generation(corpus, provider=provider)
        require(len(plan.keys) <= MAX_DOCUMENTS, "MANIFEST_DOCUMENT_BUDGET")
        known = _load_expected(directory, plan)
        require(previous_plan is None or previous_generation is None, "PRIOR_SELECTOR")
        if previous_plan is not None:
            previous_generation = generation_id(previous_plan)
        if previous_generation is not None:
            prior_doc, previous = _previous_expected(directory, previous_generation)
            if previous_plan is not None:
                require(validate_manifest(previous_plan, prior_doc) == previous, "MANIFEST_MISMATCH")
            _merge_known(known, previous)
        if _exists(_path(directory, plan)):
            expected, encoded, reused = _stage(
                generation_id(plan), zip(plan.keys, plan.texts, strict=True), index, encoder, known
            )
        else:
            expected, encoded, reused = _stage_resumable(
                directory, plan, index, encoder, known, max_batches
            )
        scope = {"provider": provider} if provider is not None else {}
        if len(expected) < len(plan.keys):
            with locked_recheck_generation(corpus, plan, witness, provider=provider):
                return {"status": "BUILDING", "staged": len(expected), "distinct": len(plan.keys),
                        "encoded": encoded, "reused": reused, **scope}
        doc = create_manifest(plan, expected)
        record = _ready_record(doc)
        path = _ready_path(directory, plan)
        if _exists(path):
            require(_read(path) == record, "READY_RECEIPT_MISMATCH")
        require(
            index.members(expected, doc["generation"]) == len(expected),
            "MEMBERSHIP_MISMATCH",
        )
        with locked_recheck_generation(corpus, plan, witness, provider=provider):
            _publish_immutable_record(
                directory, _path(directory, plan), doc, _read, max_bytes=MAX_BYTES
            )
            created = _publish_immutable_record(
                directory, path, record, _read, max_bytes=4096
            )
    return {
        "status": "READY",
        "encoded": encoded,
        "reused": reused,
        "distinct": len(expected),
        "occurrences": plan.occurrences,
        "receipt_created": created,
        **scope,
        "currentness": plan.receipt()["currentness"],
    }


def _ready_expected(directory, plan):
    doc = _read(_path(directory, plan))
    expected = validate_manifest(plan, doc)
    require(
        _read(_ready_path(directory, plan)) == _ready_record(doc),
        "READY_RECEIPT_MISMATCH",
    )
    return expected, doc["generation"]


def _groups(corpus, plan, candidates, max_occurrences, max_bytes):
    groups = _bounded_source_groups(
        corpus, plan, candidates, max_occurrences, max_bytes
    )
    result: list[dict] = []
    for group, candidate in zip(groups, candidates[: len(groups)], strict=True):
        require(
            hashlib.sha256(group["text"].encode("utf-8")).hexdigest()
            == candidate["text_sha"],
            "SOURCE_READBACK",
        )
        row = {**group, "winning_window": candidate["winning_window"]}
        raw = json.dumps(result + [row], sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        if len(raw) > max_bytes:
            break
        result.append(row)
    return result


def search(
    corpus,
    receipt_dir,
    index,
    encoder,
    query,
    *,
    limit=8,
    max_occurrences=256,
    max_bytes=16384,
    request_ref=None,
):
    """Private opt-in search; results remain unadjudicated source evidence."""
    require(
        isinstance(query, str) and query.strip() and len(query) <= MAX_QUERY_CHARS,
        "QUERY_INVALID",
    )
    require(
        type(limit) is int and 1 <= limit <= MAX_SEARCH_CANDIDATES,
        "RESULT_LIMIT_INVALID",
    )
    require(
        type(max_occurrences) is int and 1 <= max_occurrences <= 512,
        "OCCURRENCE_LIMIT_INVALID",
    )
    require(
        type(max_bytes) is int and 2 <= max_bytes <= MAX_SEARCH_GROUP_BYTES,
        "OUTPUT_LIMIT_INVALID",
    )
    require(
        request_ref is None
        or (
            isinstance(request_ref, str) and re.fullmatch(r"[0-9a-f]{32}", request_ref)
        ),
        "REQUEST_REF_INVALID",
    )
    directory = _existing_private_dir(receipt_dir, corpus)
    require(directory is not None, "READY_RECEIPT_MISSING")
    with _refresh_lock(directory):
        plan, witness = capture_bound_generation(corpus)
        expected, generation = _ready_expected(directory, plan)
        if expected:
            vectors = encoder.encode([query], query=True)
            require(isinstance(vectors, list) and len(vectors) == 1, "VECTOR_ROSTER")
            response = index.search(vectors[0], expected, generation, limit=limit)
            require(response["generation"] == generation, "GENERATION_MISMATCH")
            candidates = response["candidates"]
            require(len(candidates) == min(limit, len(expected)), "RESULT_ROSTER")
        else:
            require(index.members(expected, generation) == 0, "MEMBERSHIP_MISMATCH")
            candidates = []
        with locked_recheck_generation(corpus, plan, witness) as current:
            groups = _groups(corpus, current, candidates, max_occurrences, max_bytes)
            result = _search_result(candidates, groups)
    return {
        **result,
        "request_ref": request_ref if request_ref is not None else uuid.uuid4().hex,
        "search_mode": "semantic",
        "feedback_required": True,
    }
