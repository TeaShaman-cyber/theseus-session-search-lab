"""Explicit snapshot-bound local full-window index; exact grouped retrieval."""

from contextlib import closing
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile

from .local_semantic import (
    SOURCE_FILENAME,
    digest,
    private_index,
    readonly,
    require,
    roster,
    source_groups,
    source_identity,
    unpack,
    vector_blob,
)
from .user2_windows import WINDOW_RECIPE, plan_stream_document

FORMAT = "local-semantic-windows-v1"
MAX_INDEX_TEXTS = 128
MAX_INDEX_WINDOWS = 2048


def _intervals(encoder, text):
    return [(w.start, w.end) for w in plan_stream_document(encoder.tokenizer, text)]


def _source(corpus):
    return (corpus / SOURCE_FILENAME).resolve(strict=True)


def _unchanged(corpus, source, identity):
    require(
        _source(corpus) == source and source_identity(source) == identity,
        "SOURCE_CHANGED",
    )


def _encode_document(encoder, text, intervals):
    recipe, windows = encoder.encode_window_stream(text)
    require(recipe == WINDOW_RECIPE, "RECIPE_MISMATCH")
    count = 0
    for window in windows:
        require(
            count < len(intervals)
            and (window["start"], window["end"]) == intervals[count],
            "WINDOW_ROSTER",
        )
        count += 1
        yield vector_blob(window["vector"])
    require(count == len(intervals), "WINDOW_ROSTER")


def _write_index(db, encoder, rows, metadata):
    db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute(
        "CREATE TABLE documents(row_id INTEGER PRIMARY KEY, text_sha TEXT NOT NULL, token_count INTEGER NOT NULL)"
    )
    db.execute(
        "CREATE TABLE windows(row_id INTEGER NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL, vector BLOB NOT NULL, vector_sha TEXT NOT NULL, PRIMARY KEY(row_id,start))"
    )
    count = 0
    for text, row_id in rows:
        intervals = _intervals(encoder, text)
        count += len(intervals)
        require(count <= MAX_INDEX_WINDOWS, "INDEX_WINDOW_BUDGET")
        vectors = _encode_document(encoder, text, intervals)
        db.execute(
            "INSERT INTO documents VALUES (?,?,?)",
            (row_id, digest(text.encode()), intervals[-1][1]),
        )
        db.executemany(
            "INSERT INTO windows VALUES (?,?,?,?,?)",
            (
                (row_id, start, end, raw, digest(raw))
                for (start, end), raw in zip(intervals, vectors, strict=True)
            ),
        )
    db.executemany(
        "INSERT INTO meta VALUES (?,?)", {**metadata, "windows": str(count)}.items()
    )
    db.commit()
    return count


def _receipt(coverage, rows, count, session_id):
    return dict(
        recipe=WINDOW_RECIPE,
        coverage=coverage,
        indexed_texts=len(rows),
        indexed_windows=count,
        scope="session" if session_id is not None else "global",
        evidence_status="UNADJUDICATED",
    )


def build(corpus, index, encoder, *, max_texts, session_id=None):
    """Build a bounded immutable sidecar; no partial publication or legacy reuse."""
    corpus, index = Path(corpus), Path(index)
    require(
        type(max_texts) is int and 1 <= max_texts <= MAX_INDEX_TEXTS,
        "INDEX_LIMIT_INVALID",
    )
    private_index(index, corpus)
    require(not index.exists(), "INDEX_EXISTS")
    source = _source(corpus)
    identity = source_identity(source)
    with readonly(source) as db:
        rows, coverage = roster(db, session_id, max_texts)
    metadata = dict(
        format=FORMAT,
        recipe=WINDOW_RECIPE,
        source_sha256=identity,
        session=json.dumps(session_id),
        coverage=coverage,
        cap=str(max_texts),
        count=str(len(rows)),
    )
    with tempfile.TemporaryDirectory(
        prefix=".semantic-windows-", dir=index.parent
    ) as directory:
        tmp = Path(directory) / "index.sqlite3"
        tmp.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(tmp)) as db:
            count = _write_index(db, encoder, rows, metadata)
        _unchanged(corpus, source, identity)
        try:
            os.link(tmp, index)
        except FileExistsError:
            raise ValueError("INDEX_EXISTS") from None
    return _receipt(coverage, rows, count, session_id)


def _metadata(db, identity):
    meta = dict(db.execute("SELECT key,value FROM meta"))
    require(meta.get("format") == FORMAT, "INDEX_FORMAT")
    require(meta.get("recipe") == WINDOW_RECIPE, "RECIPE_MISMATCH")
    require(meta.get("source_sha256") == identity, "SOURCE_MISMATCH")
    require(
        set(meta)
        == {
            "format",
            "recipe",
            "source_sha256",
            "session",
            "coverage",
            "cap",
            "count",
            "windows",
        },
        "INDEX_META",
    )
    cap, count = int(meta["cap"]), int(meta["windows"])
    require(
        1 <= cap <= MAX_INDEX_TEXTS and 0 <= count <= MAX_INDEX_WINDOWS,
        "INDEX_LIMIT_INVALID",
    )
    return meta, cap, count


def _verified_documents(db, encoder, rows, count):
    expected = {}
    for text, row_id in rows:
        intervals = _intervals(encoder, text)
        expected[row_id] = (digest(text.encode()), intervals)
    actual = list(
        db.execute(
            "SELECT row_id,text_sha,token_count FROM documents LIMIT ?",
            (MAX_INDEX_TEXTS + 1,),
        )
    )
    require(
        len(actual) == len(expected) and {r[0] for r in actual} == set(expected),
        "INDEX_ROSTER",
    )
    for row_id, sha, length in actual:
        source_sha, intervals = expected[row_id]
        require(sha == source_sha and length == intervals[-1][1], "INDEX_ROSTER")
    require(
        sum(len(intervals) for _, intervals in expected.values()) == count,
        "WINDOW_ROSTER",
    )
    return expected


def _rank(db, expected, query, count):
    rows = db.execute(
        "SELECT row_id,start,end,vector,vector_sha FROM windows ORDER BY row_id,start LIMIT ?",
        (MAX_INDEX_WINDOWS + 1,),
    )
    positions = dict.fromkeys(expected, 0)
    best: dict[int, tuple[float, int, int]] = {}
    seen = 0
    for row_id, start, end, raw, sha in rows:
        require(row_id in expected, "WINDOW_ROSTER")
        intervals = expected[row_id][1]
        pos = positions[row_id]
        require(
            pos < len(intervals) and (start, end) == intervals[pos], "WINDOW_ROSTER"
        )
        require(digest(raw) == sha, "VECTOR_DIGEST")
        vector = unpack(raw)
        score = math.fsum(a * b for a, b in zip(vector, query, strict=True))
        if row_id not in best or score > best[row_id][0]:
            best[row_id] = (score, start, end)
        positions[row_id] += 1
        seen += 1
    require(
        seen == count and all(positions[i] == len(v[1]) for i, v in expected.items()),
        "WINDOW_ROSTER",
    )
    return sorted(
        ((score, i, start, end) for i, (score, start, end) in best.items()),
        key=lambda row: (-row[0], row[1]),
    )


def retrieve(corpus, index, encoder, query, *, limit=8):
    """Rank complete source text groups before top-K, not individual windows."""
    require(
        isinstance(query, str) and query.strip() and len(query) <= 8192, "QUERY_INVALID"
    )
    require(type(limit) is int and 1 <= limit <= 20, "RESULT_LIMIT_INVALID")
    corpus, index = Path(corpus), Path(index)
    private_index(index, corpus)
    source = _source(corpus)
    identity = source_identity(source)
    with readonly(index) as idx, readonly(source) as db:
        idx.execute("BEGIN")
        meta, cap, count = _metadata(idx, identity)
        session_id = json.loads(meta["session"])
        rows, coverage = roster(db, session_id, cap)
        require(
            meta["coverage"] == coverage and int(meta["count"]) == len(rows),
            "INDEX_COVERAGE",
        )
        expected = _verified_documents(idx, encoder, rows, count)
        vectors = encoder.encode([query], query=True)
        require(len(vectors) == 1, "VECTOR_ROSTER")
        ranks = _rank(idx, expected, unpack(vector_blob(vectors[0])), count)[:limit]
        by_id = {i: t for t, i in rows}
        groups = source_groups(
            db, [(by_id[i], score) for score, i, _, _ in ranks], session_id
        )
        for group, (_, _, start, end) in zip(groups, ranks, strict=True):
            group["winning_window"] = {"start": start, "end": end}
    _unchanged(corpus, source, identity)
    return {**_receipt(coverage, rows, count, session_id), "groups": groups}
