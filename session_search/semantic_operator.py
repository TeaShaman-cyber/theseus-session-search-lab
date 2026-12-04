"""Operator CLI for qualified semantic generation capture, refresh and status."""
from __future__ import annotations

import argparse
import errno
from contextlib import contextmanager
from types import ModuleType

fcntl: ModuleType | None
try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - operator refresh is currently POSIX-only.
    fcntl = None
else:
    fcntl = _fcntl
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

from opentelemetry import metrics, trace

from .accepted_membership import CURRENTNESS
from .corpus_store import CorpusPaths, resolve_corpus_root
from .embedding_service import checked_batch
from .local_semantic import RECIPE, SCOPES, readonly, require, source_groups
from .qdrant_index import QdrantIndex
from .semantic_generation import (
    capture_bound_generation, capture_generation, locked_generation,
    locked_recheck_generation, qualify_generation,
)
from .semantic_transport import EmbeddingHTTPClient, QdrantHTTPTransport
from .strict_json import StrictJsonError, loads_strict


READY_SCHEMA = "theseus.session-search-semantic-ready.v1"
HASH = re.compile(r"[0-9a-f]{64}")
SAFE_ERROR = re.compile(r"[A-Z0-9_:-]{1,128}")
TELEMETRY_SCOPE = "session_search.semantic_operator"


def _receipt_location(path, corpus):
    path = Path(os.path.abspath(Path(path).expanduser()))
    corpus = Path(corpus).expanduser().resolve(strict=True)
    if path == corpus or path.is_relative_to(corpus):
        raise ValueError("SEMANTIC_RECEIPT_LOCATION")
    return path


def _safe_parent(st):
    mode = stat.S_IMODE(st.st_mode)
    return st.st_uid in (0, os.getuid()) and (
        not (mode & 0o022) or bool(mode & stat.S_ISVTX)
    )


def _open_receipt_dir(path, corpus, *, create):
    path = _receipt_location(path, corpus)
    flags = (
        os.O_RDONLY
        | os.O_DIRECTORY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            parent_st = os.fstat(fd)
            if not _safe_parent(parent_st):
                raise ValueError("SEMANTIC_RECEIPT_PARENT_UNSAFE")
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    return None
                os.mkdir(part, mode=0o700, dir_fd=fd)
                os.fsync(fd)
                child = os.open(part, flags, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise ValueError("SEMANTIC_RECEIPT_SYMLINK") from None
                raise ValueError("SEMANTIC_RECEIPT_PATH") from None
            os.close(fd)
            fd = child
        final = os.fstat(fd)
        if not stat.S_ISDIR(final.st_mode):
            raise ValueError("SEMANTIC_RECEIPT_NOT_PRIVATE")
        if final.st_uid != os.getuid() or stat.S_IMODE(final.st_mode) & 0o077:
            raise ValueError("SEMANTIC_RECEIPT_NOT_PRIVATE")
        observed = path.resolve(strict=True)
        corpus = Path(corpus).expanduser().resolve(strict=True)
        if observed == corpus or observed.is_relative_to(corpus):
            raise ValueError("SEMANTIC_RECEIPT_LOCATION")
        return observed
    finally:
        os.close(fd)


def _private_dir(path, corpus):
    return _open_receipt_dir(path, corpus, create=True)


def _existing_private_dir(path, corpus):
    return _open_receipt_dir(path, corpus, create=False)


def ready_receipt_path(receipt_dir, generation):
    if not isinstance(generation, str) or not HASH.fullmatch(generation):
        raise ValueError("GENERATION_INVALID")
    return Path(receipt_dir) / f"ready-{generation}.json"


@contextmanager
def _refresh_lock(receipt_dir):
    if fcntl is None:
        raise ValueError("POSIX_REQUIRED")
    path = Path(receipt_dir) / ".refresh.lock"
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError:
        raise ValueError("SEMANTIC_REFRESH_LOCK") from None
    try:
        mode = stat.S_IMODE(os.fstat(fd).st_mode)
        if mode & 0o077:
            raise ValueError("SEMANTIC_REFRESH_LOCK_NOT_PRIVATE")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("SEMANTIC_REFRESH_LOCKED") from None
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _ready_record(source):
    keys = (
        "recipe",
        "generation",
        "accepted_set_sha256",
        "occurrence_sha256",
        "content_sha256",
        "occurrences",
        "distinct",
        "verification_level",
        "currentness",
    )
    try:
        record = {key: source[key] for key in keys}
    except (KeyError, TypeError):
        raise ValueError("SEMANTIC_READY_SCHEMA") from None
    for key in ("generation", "accepted_set_sha256", "occurrence_sha256", "content_sha256"):
        if not isinstance(record[key], str) or not HASH.fullmatch(record[key]):
            raise ValueError("SEMANTIC_READY_SCHEMA")
    if (
        record["recipe"] != RECIPE
        or record["verification_level"] != "projection_consistency"
        or record["currentness"] != CURRENTNESS
        or type(record["occurrences"]) is not int
        or type(record["distinct"]) is not int
        or record["occurrences"] < record["distinct"]
        or record["distinct"] < 0
    ):
        raise ValueError("SEMANTIC_READY_SCHEMA")
    return {
        "schema": READY_SCHEMA,
        "status": "READY",
        **record,
        "evidence_status": "UNADJUDICATED",
    }


def _read_ready(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("SEMANTIC_RECEIPT_FILE")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("SEMANTIC_RECEIPT_FILE_NOT_PRIVATE")
    try:
        value = loads_strict(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, StrictJsonError, OSError):
        raise ValueError("SEMANTIC_RECEIPT_INVALID") from None
    if not isinstance(value, dict) or value.get("schema") != READY_SCHEMA:
        raise ValueError("SEMANTIC_RECEIPT_INVALID")
    return value


def _publish_ready(receipt_dir, corpus, record):
    receipt_dir = _private_dir(receipt_dir, corpus)
    destination = ready_receipt_path(receipt_dir, record["generation"])
    return _publish_immutable_record(receipt_dir, destination, record, _read_ready)


def _publish_immutable_record(receipt_dir, destination, record, read_record, *, max_bytes=None):
    payload = (
        json.dumps(
            record,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    require(max_bytes is None or len(payload) <= max_bytes, "MANIFEST_FILE_BUDGET")
    fd, temp_name = tempfile.mkstemp(prefix=".semantic-ready-", dir=receipt_dir)
    created = False
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp_name, destination)
            created = True
        except FileExistsError:
            if read_record(destination) != record:
                raise ValueError("SEMANTIC_RECEIPT_CONFLICT") from None
        directory_fd = os.open(receipt_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        Path(temp_name).unlink(missing_ok=True)
    if read_record(destination) != record:
        raise ValueError("SEMANTIC_RECEIPT_READBACK")
    return created


def capture_status(corpus):
    plan = capture_generation(corpus)
    receipt = plan.receipt()
    return {
        "status": "CAPTURED",
        "occurrences": plan.occurrences,
        "distinct": len(plan.keys),
        "verification_level": receipt["verification_level"],
        "currentness": receipt["currentness"],
    }


def operator_refresh(corpus, receipt_dir, index, execute, *, batch_size=128):
    receipt_dir = _private_dir(receipt_dir, corpus)
    with _refresh_lock(receipt_dir):
        preflight = capture_generation(corpus)
        expected = _ready_record(preflight.receipt())
        generation = preflight.generation
        existing = ready_receipt_path(receipt_dir, generation)
        if existing.is_symlink() or existing.exists():
            if _read_ready(existing) != expected:
                raise ValueError("SEMANTIC_RECEIPT_CONFLICT")
        del preflight
        result = qualify_generation(
            corpus,
            index,
            execute,
            batch_size=batch_size,
            expected_generation=generation,
        )
        record = _ready_record(result)
        with locked_generation(corpus, "semantic-ready-publish") as current:
            if _ready_record(current.receipt()) != record:
                raise ValueError("SOURCE_CHANGED")
            created = _publish_ready(receipt_dir, corpus, record)
    return {
        "status": "READY",
        "occurrences": result["occurrences"],
        "distinct": result["distinct"],
        "encoded": result["encoded"],
        "reused": result["reused"],
        "batches": result["batches"],
        "receipt_created": created,
        "verification_level": result["verification_level"],
        "currentness": result["currentness"],
        "evidence_status": result["evidence_status"],
    }


def operator_status(corpus, receipt_dir, index):
    plan = capture_generation(corpus)
    expected = _ready_record({**plan.receipt(), "evidence_status": "UNADJUDICATED"})
    receipt_dir = _existing_private_dir(receipt_dir, corpus)
    base = {
        "occurrences": plan.occurrences,
        "distinct": len(plan.keys),
        "verification_level": expected["verification_level"],
        "currentness": expected["currentness"],
        "evidence_status": "UNADJUDICATED",
    }
    if receipt_dir is None:
        return {"status": "UNREADY", "reason": "READY_RECEIPT_MISSING", **base}
    path = ready_receipt_path(receipt_dir, plan.generation)
    if not path.exists():
        return {"status": "UNREADY", "reason": "READY_RECEIPT_MISSING", **base}
    if _read_ready(path) != expected:
        return {"status": "UNREADY", "reason": "READY_RECEIPT_MISMATCH", **base}
    members = index.members(plan.generation)
    after = capture_generation(corpus)
    if after != plan:
        after_receipt = after.receipt()
        return {
            "status": "UNREADY",
            "reason": "SOURCE_CHANGED",
            "occurrences": after.occurrences,
            "distinct": len(after.keys),
            "verification_level": after_receipt["verification_level"],
            "currentness": after_receipt["currentness"],
            "evidence_status": "UNADJUDICATED",
        }
    if members != list(plan.keys):
        return {"status": "UNREADY", "reason": "MEMBERSHIP_MISMATCH", **base}
    return {"status": "READY", **base}


def _require_ready(receipt_dir, plan, index):
    path = ready_receipt_path(receipt_dir, plan.generation)
    require(path.exists(), "READY_RECEIPT_MISSING")
    require(_read_ready(path) == _ready_record(plan.receipt()), "READY_RECEIPT_MISMATCH")
    require(index.members(plan.generation) == list(plan.keys), "MEMBERSHIP_MISMATCH")


def _query_candidates(index, execute, plan, query, limit):
    if not plan.keys:
        return []
    request = {"recipe": RECIPE, "kind": "query", "texts": [query]}
    checked_batch(request)
    response = execute(request)
    require(isinstance(response, dict) and set(response) == {"recipe", "vectors"}, "ENCODER_RESPONSE")
    require(response["recipe"] == RECIPE, "RECIPE_MISMATCH")
    vectors = response["vectors"]
    require(isinstance(vectors, list) and len(vectors) == 1, "VECTOR_ROSTER")
    result = index.search(vectors[0], plan.generation, limit=limit)
    require(result["generation"] == plan.generation, "GENERATION_MISMATCH")
    candidates = result["candidates"]
    require(len(candidates) == min(limit, len(plan.keys)), "RESULT_ROSTER")
    require(len({c["text_sha"] for c in candidates}) == len(candidates), "RESULT_ROSTER")
    return candidates


def _source_counts(db, texts):
    placeholders = ",".join("?" for _ in texts)
    counts = dict(db.execute(
        "SELECT text,COUNT(*) FROM messages WHERE " + SCOPES
        + " AND text IN (" + placeholders + ") GROUP BY text",
        texts,
    ))
    require(set(counts) == set(texts), "SOURCE_READBACK")
    return counts


def _admissible_prefix(selected, counts, max_occurrences, max_bytes):
    prefix, occurrences, text_bytes = [], 0, 0
    for text, score in selected:
        occurrences += counts[text]
        text_bytes += len(text.encode("utf-8"))
        # Raw UTF-8 bytes are a lower bound on the JSON group budget.
        if occurrences > max_occurrences or text_bytes > max_bytes:
            break
        prefix.append((text, score))
    return prefix


def _bounded_source_groups(corpus, plan, candidates, max_occurrences, max_bytes):
    if not candidates:
        return []
    by_key = dict(zip(plan.keys, plan.texts, strict=True))
    require(all(c["text_sha"] in by_key for c in candidates), "SOURCE_READBACK")
    selected = [(by_key[c["text_sha"]], c["score"]) for c in candidates]
    with readonly(CorpusPaths.from_root(Path(corpus)).db) as db:
        counts = _source_counts(db, [text for text, _ in selected])
        prefix = _admissible_prefix(selected, counts, max_occurrences, max_bytes)
        fetched = source_groups(db, prefix, None) if prefix else []
    require([g["text"] for g in fetched] == [text for text, _ in prefix], "SOURCE_READBACK")
    require(all(g["occurrence_count"] == counts[g["text"]] == len(g["occurrences"])
                for g in fetched), "SOURCE_READBACK")
    groups: list[dict[str, object]] = []
    for group in fetched:
        packed = json.dumps(groups + [group], sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(packed) > max_bytes:
            break
        groups.append(group)
    return groups


def _search_result(candidates, groups):
    truncated = len(groups) != len(candidates)
    return {
        "status": "FOUND" if groups else ("TRUNCATED" if truncated else "NO_SIGNAL"),
        "coverage": "COMPLETE_PROJECTION",
        "currentness": CURRENTNESS,
        "verification_level": "projection_consistency",
        "evidence_status": "UNADJUDICATED",
        "candidate_count": len(candidates),
        "output_truncated": truncated,
        "groups": groups,
    }


MAX_SEARCH_QUERIES = 8
MAX_SEARCH_GROUP_BYTES = 1048576
# Each Unicode code point can occupy 12 JSON characters as an escaped surrogate pair.
MAX_SEARCH_BATCH_INPUT = MAX_SEARCH_QUERIES * 8192 * 12 + 128


def operator_search_batch(corpus, receipt_dir, index, execute, queries, *, limit=8,
                          max_occurrences=256, max_bytes=16384, byte_witness=False):
    """Reuse one verified generation within an atomic bounded query batch."""
    require(isinstance(queries, (list, tuple)) and 1 <= len(queries) <= MAX_SEARCH_QUERIES,
            "QUERY_BATCH_SIZE")
    require(all(isinstance(q, str) and q.strip() and len(q) <= 8192 for q in queries),
            "QUERY_INVALID")
    # Freeze caller-owned mutable input before any external work.
    queries = tuple(queries)
    for query in queries:
        checked_batch({"recipe": RECIPE, "kind": "query", "texts": [query]})
    require(type(limit) is int and 1 <= limit <= 20, "RESULT_LIMIT_INVALID")
    require(type(max_occurrences) is int and 1 <= max_occurrences <= 512, "OCCURRENCE_LIMIT_INVALID")
    require(type(max_bytes) is int and 2 <= max_bytes <= MAX_SEARCH_GROUP_BYTES, "OUTPUT_LIMIT_INVALID")
    require(len(queries) * max_bytes <= MAX_SEARCH_GROUP_BYTES, "BATCH_OUTPUT_LIMIT_INVALID")
    require(type(byte_witness) is bool, "BYTE_WITNESS_INVALID")
    receipt_dir = _existing_private_dir(receipt_dir, corpus)
    require(receipt_dir is not None, "READY_RECEIPT_MISSING")
    with _refresh_lock(receipt_dir):
        if byte_witness:
            plan, witness = capture_bound_generation(corpus)
        else:
            plan, witness = capture_generation(corpus), None
        _require_ready(receipt_dir, plan, index)
        candidate_sets = [_query_candidates(index, execute, plan, q, limit) for q in queries]
        recheck = (locked_recheck_generation(corpus, plan, witness) if byte_witness
                   else locked_generation(corpus, "semantic-search-readback"))
        with recheck as current:
            require(current == plan, "SOURCE_CHANGED")
            results = [
                _search_result(candidates, _bounded_source_groups(
                    corpus, current, candidates, max_occurrences, max_bytes))
                for candidates in candidate_sets
            ]
    return {"query_count": len(queries), "results": results}


def operator_search(corpus, receipt_dir, index, execute, query, *, limit=8,
                    max_occurrences=256, max_bytes=16384, byte_witness=False):
    """Discover candidates in one verified READY generation; source remains authority."""
    return operator_search_batch(
        corpus, receipt_dir, index, execute, [query], limit=limit,
        max_occurrences=max_occurrences, max_bytes=max_bytes, byte_witness=byte_witness,
    )["results"][0]


def _env(name):
    value = os.environ.get(name)
    if not isinstance(value, str) or not value:
        raise ValueError("CONFIG_MISSING_" + name.removeprefix("SESSION_SEARCH_"))
    return value


def _index_from_env():
    transport = QdrantHTTPTransport(
        _env("SESSION_SEARCH_QDRANT_COLLECTION_URL"),
        api_key=os.environ.get("SESSION_SEARCH_QDRANT_API_KEY") or None,
    )
    return QdrantIndex(
        transport,
        trace.get_tracer(TELEMETRY_SCOPE),
        metrics.get_meter(TELEMETRY_SCOPE),
    )


def _execute_from_env():
    mode = _env("SESSION_SEARCH_EMBEDDING_MODE")
    if mode == "http":
        return EmbeddingHTTPClient(
            _env("SESSION_SEARCH_EMBEDDING_URL"),
            _env("SESSION_SEARCH_EMBEDDING_TOKEN"),
        ).execute
    if mode == "local":
        from .embedding_service import EmbeddingService
        from .local_user2 import User2Encoder

        model = Path(_env("SESSION_SEARCH_LOCAL_MODEL")).expanduser().resolve(strict=True)
        service = None

        def execute(payload, *, traceparent=None):
            nonlocal service
            if service is None:
                service = EmbeddingService(
                    lambda: User2Encoder(model),
                    trace.get_tracer(TELEMETRY_SCOPE),
                    metrics.get_meter(TELEMETRY_SCOPE),
                )
            return service.execute(payload, traceparent=traceparent)

        return execute
    raise ValueError("EMBEDDING_MODE")


def _safe_error(exc):
    message = str(exc)
    if SAFE_ERROR.fullmatch(message):
        return message
    return type(exc).__name__


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Capture, refresh, verify and search one qualified semantic generation."
    )
    parser.add_argument("--corpus")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("capture")
    refresh = sub.add_parser("refresh")
    refresh.add_argument("--batch-size", type=int, default=128)
    sub.add_parser("status")
    search = sub.add_parser("search", help="Private opt-in local query read from stdin")
    search.add_argument("--limit", type=int, default=8)
    search.add_argument("--max-occurrences", type=int, default=256)
    search.add_argument("--max-bytes", type=int, default=16384)
    batch = sub.add_parser("search-batch", help="Private JSON query array read from stdin")
    batch.add_argument("--limit", type=int, default=8)
    batch.add_argument("--max-occurrences", type=int, default=256)
    batch.add_argument("--max-bytes", type=int, default=16384)
    for command in (search, batch):
        command.add_argument("--byte-witness", action="store_true",
                             help="Opt in to request-local byte equality with full fallback")
    start = sub.add_parser("search-start", help="Capture a private continuation snapshot")
    start.add_argument("--snapshot-dir", required=True)
    start.add_argument("--source-mode", choices=("strict", "historical"), default="strict")
    start.add_argument("--candidate-budget", type=int, default=20)
    start.add_argument("--page-size", type=int, default=5)
    start.add_argument("--max-occurrences", type=int, default=256)
    start.add_argument("--max-bytes", type=int, default=16384)
    page = sub.add_parser("search-page", help="Continue a private snapshot without retrieval")
    page.add_argument("--snapshot-dir", required=True)
    page.add_argument("--cursor")
    close = sub.add_parser("search-close", help="Close a private snapshot")
    close.add_argument("--snapshot-dir", required=True)
    args = parser.parse_args(argv)
    try:
        corpus = resolve_corpus_root(args.corpus)
        if args.command == "capture":
            result = capture_status(corpus)
        elif args.command in ("search-page", "search-close"):
            from .semantic_pages import continue_search, close_search

            result = (continue_search(corpus, args.snapshot_dir, args.cursor)
                      if args.command == "search-page" else close_search(corpus, args.snapshot_dir))
        elif args.command == "search-start":
            from .semantic_pages import start_search

            require(_env("SESSION_SEARCH_EMBEDDING_MODE") == "local", "SEARCH_LOCAL_MODE_REQUIRED")
            result = start_search(
                corpus, _env("SESSION_SEARCH_SEMANTIC_RECEIPT_DIR"), _index_from_env(),
                _execute_from_env(), sys.stdin.read(8193), args.snapshot_dir,
                candidate_budget=args.candidate_budget, page_size=args.page_size,
                max_occurrences=args.max_occurrences, max_bytes=args.max_bytes,
                source_mode=args.source_mode,
            )
        else:
            receipt_dir = _env("SESSION_SEARCH_SEMANTIC_RECEIPT_DIR")
            index = _index_from_env()
            if args.command == "status":
                result = operator_status(corpus, receipt_dir, index)
            elif args.command == "search":
                require(_env("SESSION_SEARCH_EMBEDDING_MODE") == "local", "SEARCH_LOCAL_MODE_REQUIRED")
                result = operator_search(
                    corpus, receipt_dir, index, _execute_from_env(),
                    sys.stdin.read(8193), limit=args.limit,
                    max_occurrences=args.max_occurrences, max_bytes=args.max_bytes,
                    byte_witness=args.byte_witness,
                )
            elif args.command == "search-batch":
                require(_env("SESSION_SEARCH_EMBEDDING_MODE") == "local", "SEARCH_LOCAL_MODE_REQUIRED")
                raw = sys.stdin.read(MAX_SEARCH_BATCH_INPUT + 1)
                require(len(raw) <= MAX_SEARCH_BATCH_INPUT, "QUERY_BATCH_INPUT_LIMIT")
                try:
                    queries = loads_strict(raw)
                except StrictJsonError:
                    raise ValueError("QUERY_BATCH_JSON") from None
                result = operator_search_batch(
                    corpus, receipt_dir, index, _execute_from_env(), queries,
                    limit=args.limit, max_occurrences=args.max_occurrences,
                    max_bytes=args.max_bytes,
                    byte_witness=args.byte_witness,
                )
            else:
                result = operator_refresh(
                    corpus,
                    receipt_dir,
                    index,
                    _execute_from_env(),
                    batch_size=args.batch_size,
                )
    except Exception as exc:
        print("SEMANTIC_OPERATOR_FAILED:" + _safe_error(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
