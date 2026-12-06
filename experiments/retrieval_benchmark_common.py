"""Shared pure plumbing for private Session Search retrieval benchmarks."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import time

from session_search.search import search_corpus
from session_search.strict_json import loads_strict

DEPTH = 10
HEX64 = set("0123456789abcdef")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_sha(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX64


def median_value(values):
    ordered = sorted(values)
    if not ordered:
        raise ValueError("MEDIAN_EMPTY")
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def top_metrics(order: list[str], target: str, sizes: dict[str, int], *, depth: int = DEPTH) -> dict:
    bounded = order[:depth]
    try:
        rank = bounded.index(target) + 1
    except ValueError:
        rank = None
    cuts = sorted(k for k in {1, 3, 5, depth} if k <= depth)
    return {
        f"rank_at_{depth}": rank,
        f"reciprocal_rank_at_{depth}": 0.0 if rank is None else 1.0 / rank,
        "hits": {f"top{k}": target in bounded[:k] for k in cuts},
        "returned_groups": len(bounded),
        "returned_source_bytes": sum(sizes[key] for key in bounded),
    }


def _read_json(path: Path, limit: int) -> dict:
    raw = path.read_bytes()
    if len(raw) > limit:
        raise ValueError("JSON_LIMIT")
    try:
        value = loads_strict(raw.decode("utf-8"))
    except Exception as exc:
        raise ValueError("JSON_INVALID") from exc
    if not isinstance(value, dict):
        raise ValueError("JSON_SCHEMA")
    return value


def _private_file(path: Path) -> None:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("PRIVATE_FILE_MODE")


def _private_directory(path: Path) -> None:
    try:
        info = path.stat()
    except FileNotFoundError:
        path.mkdir(parents=True, mode=0o700)
        info = path.stat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("PRIVATE_PARENT_MODE")


def _atomic_private_json(path: Path, value: dict) -> bool:
    _private_directory(path.parent)
    raw = (
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
    ).encode()

    if path.exists():
        _private_file(path)
        if path.read_bytes() == raw:
            return False
        raise ValueError("PRIVATE_RESULT_EXISTS")

    fd, tmp_name = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, raw)
        os.fsync(fd)
        os.close(fd)
        fd = -1
        _private_file(tmp)
        if tmp.read_bytes() != raw:
            raise ValueError("PRIVATE_RESULT_READBACK")
        try:
            os.link(tmp, path)
        except FileExistsError:
            _private_file(path)
            if path.read_bytes() == raw:
                return False
            raise ValueError("PRIVATE_RESULT_EXISTS") from None
        _private_file(path)
        if path.read_bytes() != raw:
            raise ValueError("PRIVATE_RESULT_READBACK")
        return True
    finally:
        if fd != -1:
            os.close(fd)
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _timed(call):
    start = time.monotonic_ns()
    value = call()
    return value, (time.monotonic_ns() - start) / 1_000_000.0


def _arm(order, target, sizes, latency_ms, **extra):
    return {**top_metrics(order, target, sizes), "latency_ms": latency_ms, **extra}


def _load_case_texts(corpus: Path, row: dict) -> tuple[str, str]:
    db_path = corpus / "corpus.sqlite3"
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        got = dict(
            db.execute(
                "SELECT row_id,text FROM messages WHERE row_id IN (?,?)",
                (row["query_row_id"], row["target_row_id"]),
            ).fetchall()
        )
    if set(got) != {row["query_row_id"], row["target_row_id"]}:
        raise ValueError("PANEL_SOURCE_ROW")
    query = got[row["query_row_id"]]
    target = got[row["target_row_id"]]
    if _sha(query) != row["query_text_sha"] or _sha(target) != row["target_text_sha"]:
        raise ValueError("PANEL_SOURCE_SHA")
    return query, target


def _lexical_order(corpus: Path, query: str, *, recall: bool, depth: int = DEPTH) -> list[str]:
    groups = search_corpus(
        corpus,
        query,
        ["dialogue", "evidence"],
        depth,
        recall=recall,
        candidate_budget=30,
    )
    return [_sha(group["text"]) for group in groups]
