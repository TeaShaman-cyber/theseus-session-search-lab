"""Experiment 079: full-generation lexical/semantic generalization benchmark.

Private query/target material stays on the governed VM.  This harness mutates no
production state.  Complete MaxSim membership is verified once before the batch;
per-query semantic calls use the same exact generation-filtered query and selected
matrix readback as MaxSimIndex.search without repeating the full membership scroll.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import struct
import tempfile
import time

from session_search.search import fts_query, search_corpus
from session_search.strict_json import loads_strict

PANEL_SCHEMA = "theseus.session-search-experiment-079-panel.v1"
PRIVATE_SCHEMA = "theseus.session-search-experiment-079-private-result.v1"
PUBLIC_SCHEMA = "theseus.session-search-experiment-079-result.v1"
DEPTH = 10
HEX64 = set("0123456789abcdef")
STRATA = ("RU/short", "RU/long", "EN/short", "EN/long")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_sha(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX64


def validate_panel(panel: dict) -> dict:
    if not isinstance(panel, dict) or panel.get("schema") != PANEL_SCHEMA:
        raise ValueError("PANEL_SCHEMA")
    if panel.get("status") != "FROZEN_PRE_RANKING":
        raise ValueError("PANEL_NOT_FROZEN")
    selection = panel.get("selection")
    if not isinstance(selection, dict) or selection.get("score_calls_before_freeze") != 0:
        raise ValueError("PANEL_SELECTED_AFTER_SCORE")
    rows = panel.get("selected")
    if not isinstance(rows, list) or not rows:
        raise ValueError("PANEL_EMPTY")
    pair_keys = set()
    sessions = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("PANEL_ROW")
        for key in ("pair_key", "query_text_sha", "target_text_sha"):
            if not _is_sha(row.get(key)):
                raise ValueError("PANEL_IDENTITY")
        if row["pair_key"] in pair_keys:
            raise ValueError("PANEL_DUPLICATE_PAIR")
        pair_keys.add(row["pair_key"])
        session_id = row.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("PANEL_SESSION")
        if session_id in sessions:
            raise ValueError("PANEL_DUPLICATE_SESSION")
        sessions.add(session_id)
        if type(row.get("query_row_id")) is not int or type(row.get("target_row_id")) is not int:
            raise ValueError("PANEL_ROW_ID")
        if row.get("language") not in {"RU", "EN"}:
            raise ValueError("PANEL_LANGUAGE")
        if row.get("target_stratum") not in {"short", "long"}:
            raise ValueError("PANEL_STRATUM")
    return panel


def macro_mean(values: dict[str, float]) -> float:
    if set(values) != set(STRATA):
        raise ValueError("MACRO_STRATA")
    return sum(values[name] for name in STRATA) / len(STRATA)


def exact_two_sided_binomial(successes: int, trials: int) -> float:
    if type(successes) is not int or type(trials) is not int or trials < 0 or successes < 0 or successes > trials:
        raise ValueError("BINOMIAL_INPUT")
    if trials == 0:
        return 1.0
    probabilities = [math.comb(trials, i) / (2**trials) for i in range(trials + 1)]
    observed = probabilities[successes]
    return min(1.0, sum(p for p in probabilities if p <= observed + 1e-15))


def holm_adjust(pvalues: dict[str, float]) -> dict[str, float]:
    if not pvalues or any(type(v) not in (float, int) or not 0 <= v <= 1 for v in pvalues.values()):
        raise ValueError("HOLM_INPUT")
    ordered = sorted(pvalues.items(), key=lambda item: (item[1], item[0]))
    adjusted = {}
    running = 0.0
    total = len(ordered)
    for index, (name, value) in enumerate(ordered):
        candidate = min(1.0, float(value) * (total - index))
        running = max(running, candidate)
        adjusted[name] = running
    return adjusted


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


def semantic_query_after_membership(index, vector, expected, generation, *, limit=DEPTH):
    """Run exact MaxSim query/readback after a separately verified membership preflight."""
    if not _is_sha(generation):
        raise ValueError("GENERATION_INVALID")
    if not isinstance(vector, (list, tuple)) or len(vector) != 384 or any(type(v) not in (float, int) or not math.isfinite(v) for v in vector):
        raise ValueError("QUERY_VECTOR")
    if abs(math.hypot(*vector) - 1.0) >= 0.001:
        raise ValueError("QUERY_VECTOR_NORM")
    try:
        query = list(struct.unpack("<384f", struct.pack("<384f", *vector)))
    except (OverflowError, struct.error):
        raise ValueError("QUERY_VECTOR") from None
    if type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("RESULT_LIMIT_INVALID")
    result = index._call(
        "POST",
        "/points/query?consistency=all",
        {
            "query": [query],
            "filter": {"must": [{"key": "generations", "match": {"value": generation}}]},
            "limit": limit,
            "params": {"exact": True, "quantization": {"ignore": True}},
            "with_payload": True,
            "with_vector": False,
        },
    )
    selected = index._selected(result, expected, limit)
    candidates = index._verify_batch(
        list(selected), selected, expected, generation, query
    )
    if len(candidates) != min(limit, len(expected)):
        raise ValueError("RESULT_ROSTER")
    return {"generation": generation, "evidence_status": "UNADJUDICATED", "candidates": candidates}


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


def _atomic_private_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    raw = (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    fd, tmp_name = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, raw)
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.link(tmp, path)
        os.unlink(tmp)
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


def _lexical_order(corpus: Path, query: str, *, recall: bool) -> list[str]:
    groups = search_corpus(
        corpus,
        query,
        ["dialogue", "evidence"],
        DEPTH,
        recall=recall,
        candidate_budget=30,
    )
    return [_sha(group["text"]) for group in groups]


def _build_bm25_reference(corpus: Path, expected_keys: set[str]):
    source = sqlite3.connect((corpus / "corpus.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    texts = {}
    for row in source.execute("SELECT text FROM messages"):
        key = _sha(row["text"])
        prior = texts.get(key)
        if prior is not None and prior != row["text"]:
            raise ValueError("SHA_COLLISION")
        texts[key] = row["text"]
    source.close()
    if set(texts) != expected_keys:
        raise ValueError("MATCHED_ROSTER_MISMATCH")
    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE docs USING fts5(body)")
    ordered = sorted(texts.items())
    db.executemany("INSERT INTO docs(rowid,body) VALUES(?,?)", ((i + 1, text) for i, (_key, text) in enumerate(ordered)))
    return db, ordered, texts


def _bm25_order(db, ordered, query: str) -> list[str]:
    rows = db.execute(
        "SELECT rowid FROM docs WHERE docs MATCH ? ORDER BY bm25(docs),rowid LIMIT ?",
        (fts_query(query, operator="OR"), DEPTH),
    ).fetchall()
    return [ordered[rowid - 1][0] for (rowid,) in rows]


def _verify_matched_projection(corpus: Path, manifest: dict):
    from session_search.semantic_generation import _build_plan
    db_path = corpus / "corpus.sqlite3"
    _private_file(db_path)
    db = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    sessions = db.execute("SELECT count(*) FROM sessions").fetchone()[0]
    messages = db.execute("SELECT count(*) FROM messages").fetchone()[0]
    fts_rows = db.execute("SELECT count(*) FROM messages_fts").fetchone()[0]
    rows = db.execute(
        "SELECT m.session_id,s.title AS session_title,s.coverage_state AS session_coverage,"
        "s.coverage_reason AS session_coverage_reason,m.ordinal,m.message_id,m.local_identity,"
        "m.canonical_message_sha256,m.role,m.content_type,m.search_class,m.create_time,"
        "m.provider_order,m.text FROM messages m JOIN sessions s ON s.session_id=m.session_id "
        "ORDER BY m.session_id,m.ordinal,m.local_identity"
    )
    plan = _build_plan(manifest["source"]["accepted_set_sha256"], rows)
    db.close()
    if sessions != 637 or messages != 131411 or fts_rows != 131411:
        raise ValueError("MATCHED_COUNT")
    if plan.generation != manifest["source"]["generation"]:
        raise ValueError("MATCHED_GENERATION")
    if plan.occurrence_sha256 != manifest["source"]["occurrence_sha256"]:
        raise ValueError("MATCHED_OCCURRENCE")
    if plan.content_sha256 != manifest["source"]["content_sha256"]:
        raise ValueError("MATCHED_CONTENT")
    if len(plan.keys) != len(manifest["rows"]):
        raise ValueError("MATCHED_DISTINCT")
    return {"sessions": sessions, "messages": messages, "fts_rows": fts_rows, "distinct": len(plan.keys), "source_generation": plan.generation}


def _summarize(cases, membership_ms, postflight_count):
    arms = ("bm25_or", "lexical_strict", "lexical_recall", "semantic_maxsim")
    by_stratum = {}
    for stratum in STRATA:
        lang, length = stratum.split("/", 1)
        subset = [case for case in cases if case["language"] == lang and case["target_stratum"] == length]
        if not subset:
            raise ValueError("MACRO_STRATA")
        by_stratum[stratum] = {}
        for arm in arms:
            rows = [case["arms"][arm] for case in subset]
            by_stratum[stratum][arm] = {
                "n": len(rows),
                "top1_rate": sum(row["hits"]["top1"] for row in rows) / len(rows),
                "top3_rate": sum(row["hits"]["top3"] for row in rows) / len(rows),
                "top5_rate": sum(row["hits"]["top5"] for row in rows) / len(rows),
                "top10_rate": sum(row["hits"]["top10"] for row in rows) / len(rows),
                "mrr_at_10": sum(row["reciprocal_rank_at_10"] for row in rows) / len(rows),
            }
    metrics = {}
    for arm in arms:
        rows = [case["arms"][arm] for case in cases]
        metric = {
            "cases": len(rows),
            "top1_hits": sum(row["hits"]["top1"] for row in rows),
            "top3_hits": sum(row["hits"]["top3"] for row in rows),
            "top5_hits": sum(row["hits"]["top5"] for row in rows),
            "top10_hits": sum(row["hits"]["top10"] for row in rows),
            "mrr_at_10": sum(row["reciprocal_rank_at_10"] for row in rows) / len(rows),
            "latency_ms_median": median_value([row["latency_ms"] for row in rows]),
            "returned_source_bytes_total": sum(row["returned_source_bytes"] for row in rows),
        }
        for field in ("top1_rate", "top3_rate", "top5_rate", "top10_rate", "mrr_at_10"):
            metric["macro_" + field] = macro_mean({s: by_stratum[s][arm][field] for s in STRATA})
        metrics[arm] = metric
    paired = {}
    paired_pvalues = {}
    for other in ("bm25_or", "lexical_strict", "lexical_recall"):
        outcomes = Counter()
        top10 = Counter()
        for case in cases:
            srank = case["arms"]["semantic_maxsim"]["rank_at_10"]
            orank = case["arms"][other]["rank_at_10"]
            s_hit = srank is not None
            o_hit = orank is not None
            if s_hit and o_hit:
                top10["both"] += 1
            elif s_hit:
                top10["semantic_only"] += 1
            elif o_hit:
                top10["other_only"] += 1
            else:
                top10["neither"] += 1
            s = math.inf if srank is None else srank
            o = math.inf if orank is None else orank
            outcomes["semantic_gain" if s < o else "semantic_loss" if s > o else "tie"] += 1
        discordant = top10["semantic_only"] + top10["other_only"]
        pvalue = exact_two_sided_binomial(top10["semantic_only"], discordant)
        key = "semantic_vs_" + other
        paired_pvalues[key] = pvalue
        paired[key] = {
            **dict(outcomes),
            "top10_discordance": dict(top10),
            "top10_exact_two_sided_p": pvalue,
        }
    adjusted = holm_adjust(paired_pvalues)
    for key, value in adjusted.items():
        paired[key]["top10_holm_adjusted_p"] = value
    policy = {
        "strict_target_miss": sum(case["arms"]["lexical_strict"]["rank_at_10"] is None for case in cases),
        "recall_rescue_after_strict_target_miss": sum(case["arms"]["lexical_strict"]["rank_at_10"] is None and case["arms"]["lexical_recall"]["rank_at_10"] is not None for case in cases),
        "semantic_rescue_after_strict_target_miss": sum(case["arms"]["lexical_strict"]["rank_at_10"] is None and case["arms"]["semantic_maxsim"]["rank_at_10"] is not None for case in cases),
        "strict_nonempty_target_absent": sum(case["arms"]["lexical_strict"]["returned_groups"] > 0 and case["arms"]["lexical_strict"]["rank_at_10"] is None for case in cases),
        "strict_returned_group_counts": dict(sorted(Counter(case["arms"]["lexical_strict"]["returned_groups"] for case in cases).items())),
    }
    return {
        "schema": PUBLIC_SCHEMA,
        "status": "MEASURED_MATCHED_FULL_GENERATION",
        "scope": "source-linked immediate observed reply proxy; exact ChatGPT provider-scoped 44,788-text roster; not relevance adjudication",
        "cases": len(cases),
        "strata": dict(Counter(case["language"] + "/" + case["target_stratum"] for case in cases)),
        "metrics": metrics,
        "by_stratum": by_stratum,
        "paired": paired,
        "policy_diagnostic": policy,
        "semantic_membership_preflight_ms": membership_ms,
        "semantic_postflight_count": postflight_count,
        "semantic_nonzero_target_window_start": sum(bool(case["arms"]["semantic_maxsim"].get("winning_window") and case["arms"]["semantic_maxsim"]["winning_window"]["start"] > 0) for case in cases),
        "private_case_material_exported": False,
        "production_mutation": False,
    }


def run(corpus: Path, panel_path: Path, manifest_path: Path, tokenizer: Path, embedding_endpoint: str, qdrant_url: str, private_result: Path):
    from opentelemetry.metrics import NoOpMeterProvider
    from opentelemetry.trace import NoOpTracerProvider
    from session_search.maxsim_index import MaxSimIndex
    from session_search.maxsim_manifest import validate_saved_manifest
    from session_search.remote_user2 import RemoteUser2Encoder, load_tokenizer
    from session_search.semantic_transport import EmbeddingHTTPClient, QdrantHTTPTransport

    _private_file(panel_path); _private_file(manifest_path)
    panel = validate_panel(_read_json(panel_path, 4_000_000))
    manifest = _read_json(manifest_path, 32_000_000)
    expected = validate_saved_manifest(manifest, manifest.get("generation"))
    if len(expected) != 44788:
        raise ValueError("FROZEN_ROSTER_SIZE")
    projection = _verify_matched_projection(corpus, manifest)
    roster_keys = set(expected)
    bm25_db, bm25_ordering, roster_texts = _build_bm25_reference(corpus, roster_keys)
    sizes = {key: len(text.encode("utf-8")) for key, text in roster_texts.items()}

    token = os.environ.get("SESSION_SEARCH_EXPERIMENT_079_EMBEDDING_TOKEN")
    if not token:
        raise ValueError("EMBEDDING_TOKEN_MISSING")
    encoder = RemoteUser2Encoder(EmbeddingHTTPClient(embedding_endpoint, token, timeout=90), load_tokenizer(tokenizer))
    transport = QdrantHTTPTransport(qdrant_url, timeout=60)
    index = MaxSimIndex(transport, NoOpTracerProvider().get_tracer("experiment079"), NoOpMeterProvider().get_meter("experiment079"))

    membership, membership_ms = _timed(lambda: index.members(expected, manifest["generation"]))
    if membership != len(expected):
        raise ValueError("MEMBERSHIP_MISMATCH")

    cases = []
    for panel_row in panel["selected"]:
        query, target_text = _load_case_texts(corpus, panel_row)
        target = panel_row["target_text_sha"]
        if roster_texts.get(target) != target_text:
            raise ValueError("TARGET_NOT_IN_ROSTER")
        arms = {}
        order, elapsed = _timed(lambda q=query: _bm25_order(bm25_db, bm25_ordering, q))
        arms["bm25_or"] = _arm(order, target, sizes, elapsed)
        for name, recall in (("lexical_strict", False), ("lexical_recall", True)):
            order, elapsed = _timed(lambda r=recall, q=query: _lexical_order(corpus, q, recall=r))
            arms[name] = _arm(order, target, sizes, elapsed)
        vector, encode_ms = _timed(lambda q=query: encoder.encode([q], query=True)[0])
        semantic, search_ms = _timed(lambda v=vector: semantic_query_after_membership(index, v, expected, manifest["generation"], limit=DEPTH))
        order = [row["text_sha"] for row in semantic["candidates"]]
        target_candidate = next((row for row in semantic["candidates"] if row["text_sha"] == target), None)
        arms["semantic_maxsim"] = _arm(order, target, sizes, encode_ms + search_ms, query_encode_ms=encode_ms, backend_search_ms=search_ms, winning_window=None if target_candidate is None else target_candidate["winning_window"])
        cases.append({"pair_key": panel_row["pair_key"], "language": panel_row["language"], "target_stratum": panel_row["target_stratum"], "query_text_sha": panel_row["query_text_sha"], "target_text_sha": target, "arms": arms})

    postflight = index._call("POST", "/points/count?consistency=all", {"filter": {"must": [{"key": "generations", "match": {"value": manifest["generation"]}}]}, "exact": True})
    postflight_count = postflight.get("count") if isinstance(postflight, dict) else None
    if postflight_count != len(expected):
        raise ValueError("POSTFLIGHT_MEMBERSHIP_COUNT")
    projection_after = _verify_matched_projection(corpus, manifest)
    if projection_after != projection:
        raise ValueError("SOURCE_CHANGED")

    private = {"schema": PRIVATE_SCHEMA, "status": "MEASURED_MATCHED_FULL_GENERATION", "panel_status": panel["status"], "semantic_generation": manifest["generation"], "projection": projection, "cases": cases}
    _atomic_private_json(private_result, private); _private_file(private_result)
    if _read_json(private_result, 20_000_000) != private:
        raise ValueError("PRIVATE_RESULT_READBACK")
    bm25_db.close()
    return _summarize(cases, membership_ms, postflight_count)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--panel", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--embedding-endpoint", required=True)
    parser.add_argument("--qdrant-url", required=True)
    parser.add_argument("--private-result", type=Path, required=True)
    args = parser.parse_args(argv)
    result = run(args.corpus, args.panel, args.manifest, args.tokenizer, args.embedding_endpoint, args.qdrant_url, args.private_result)
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
