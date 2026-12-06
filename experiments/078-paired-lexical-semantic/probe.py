"""Experiment 078: paired lexical/semantic diagnostic on a frozen private roster.

The panel and per-case identities remain private.  Stdout is aggregate-only.
No corpus, index, deployment, plugin, or production state is mutated.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
import argparse
import json
import math
import os
from pathlib import Path
import sqlite3


from session_search.search import fts_query

from experiments.retrieval_benchmark_common import (
    _arm,
    _atomic_private_json,
    _is_sha,
    _lexical_order,
    _load_case_texts,
    _private_file,
    _read_json,
    _sha,
    _timed,
    median_value,
)

PANEL_SCHEMA = "theseus.session-search-experiment-078-panel.v1"
PRIVATE_RESULT_SCHEMA = "theseus.session-search-experiment-078-private-result.v1"
PUBLIC_RESULT_SCHEMA = "theseus.session-search-experiment-078-result.v1"
DEPTH = 10
HEX64 = set("0123456789abcdef")






def validate_panel(panel: dict) -> dict:
    if not isinstance(panel, dict) or panel.get("schema") != PANEL_SCHEMA:
        raise ValueError("PANEL_SCHEMA")
    if panel.get("status") != "FROZEN_PRE_RANKING":
        raise ValueError("PANEL_NOT_FROZEN")
    selection = panel.get("selection")
    if not isinstance(selection, dict) or selection.get("score_calls_before_freeze") != 0:
        raise ValueError("PANEL_SELECTED_AFTER_SCORE")
    selected = panel.get("selected")
    if not isinstance(selected, list) or not selected:
        raise ValueError("PANEL_EMPTY")
    seen = set()
    for row in selected:
        if not isinstance(row, dict):
            raise ValueError("PANEL_ROW")
        for key in ("pair_key", "query_text_sha", "target_text_sha"):
            if not _is_sha(row.get(key)):
                raise ValueError("PANEL_IDENTITY")
        if row["pair_key"] in seen:
            raise ValueError("PANEL_DUPLICATE_PAIR")
        seen.add(row["pair_key"])
        if type(row.get("query_row_id")) is not int or type(row.get("target_row_id")) is not int:
            raise ValueError("PANEL_ROW_ID")
        if row.get("language") not in {"RU", "EN", "MIXED"}:
            raise ValueError("PANEL_LANGUAGE")
        if row.get("target_stratum") not in {"short", "long"}:
            raise ValueError("PANEL_STRATUM")
    return panel


def bm25_order(roster: dict[str, str], query: str, operator: str) -> list[str]:
    """Rank only the frozen roster using the same SQLite FTS5/bm25 primitive as 053/054."""
    if operator not in {"OR", "AND"}:
        raise ValueError("BM25_OPERATOR")
    ordered = sorted(roster.items())
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE docs USING fts5(body)")
        db.executemany(
            "INSERT INTO docs(rowid,body) VALUES(?,?)",
            ((i + 1, text) for i, (_key, text) in enumerate(ordered)),
        )
        rows = db.execute(
            "SELECT rowid FROM docs WHERE docs MATCH ? ORDER BY bm25(docs),rowid",
            (fts_query(query, operator=operator),),
        ).fetchall()
    return [ordered[rowid - 1][0] for (rowid,) in rows]








def require_exact_roster(expected_keys, observed_keys):
    if set(observed_keys) != set(expected_keys):
        raise ValueError("ROSTER_SOURCE_MISMATCH")


def load_roster(corpus: Path, manifest: dict) -> dict[str, str]:
    from session_search.maxsim_manifest import validate_saved_manifest
    expected = validate_saved_manifest(manifest, manifest.get("generation"))
    db_path = corpus / "corpus.sqlite3"
    _private_file(db_path)
    found: dict[str, str] = {}
    searchable: set[str] = set()
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for (text,) in db.execute(
            "SELECT text FROM messages WHERE search_class IN ('dialogue','evidence') AND length(text)>0"
        ):
            key = _sha(text)
            searchable.add(key)
            if key in expected:
                prior = found.get(key)
                if prior is not None and prior != text:
                    raise ValueError("SHA_COLLISION")
                found[key] = text
    require_exact_roster(expected, searchable)
    require_exact_roster(expected, found)
    return found












def _aggregate(cases: list[dict], manifest: dict) -> dict:
    arms = sorted({name for case in cases for name in case["arms"]})
    summary = {}
    for arm in arms:
        rows = [case["arms"][arm] for case in cases]
        summary[arm] = {
            "cases": len(rows),
            "top1_hits": sum(row["hits"]["top1"] for row in rows),
            "top3_hits": sum(row["hits"]["top3"] for row in rows),
            "top5_hits": sum(row["hits"]["top5"] for row in rows),
            "top10_hits": sum(row["hits"]["top10"] for row in rows),
            "mrr_at_10": sum(row["reciprocal_rank_at_10"] for row in rows) / len(rows),
            "latency_ms_median": median_value([row["latency_ms"] for row in rows]),
            "returned_source_bytes_total": sum(row["returned_source_bytes"] for row in rows),
        }
    paired = {}
    semantic = [case["arms"]["semantic_maxsim"]["rank_at_10"] for case in cases]
    for other in ("bm25_or", "bm25_and", "lexical_strict", "lexical_recall"):
        outcomes = Counter()
        for case, srank in zip(cases, semantic, strict=True):
            orank = case["arms"][other]["rank_at_10"]
            s = math.inf if srank is None else srank
            o = math.inf if orank is None else orank
            outcomes["semantic_gain" if s < o else "semantic_loss" if s > o else "tie"] += 1
        paired["semantic_vs_" + other] = dict(outcomes)
    return {
        "schema": PUBLIC_RESULT_SCHEMA,
        "status": "MEASURED_MATCHED_ROSTER",
        "scope": "frozen 108-document private roster; source-linked next-reply proxy; not relevance adjudication",
        "cases": len(cases),
        "language": dict(Counter(case["language"] for case in cases)),
        "target_stratum": dict(Counter(case["target_stratum"] for case in cases)),
        "semantic_generation": manifest["generation"],
        "roster_distinct": manifest["source"]["distinct"],
        "depth": DEPTH,
        "metrics": summary,
        "paired": paired,
        "private_case_material_exported": False,
        "production_mutation": False,
    }




def run(corpus: Path, panel_path: Path, manifest_path: Path, tokenizer: Path,
        embedding_endpoint: str, qdrant_url: str, private_result: Path) -> dict:
    _private_file(panel_path)
    _private_file(manifest_path)
    panel = validate_panel(_read_json(panel_path, 2_000_000))
    manifest = _read_json(manifest_path, 32_000_000)
    from session_search.maxsim_manifest import validate_saved_manifest
    expected = validate_saved_manifest(manifest, manifest.get("generation"))
    roster = load_roster(corpus, manifest)
    sizes = {key: len(text.encode("utf-8")) for key, text in roster.items()}
    if len(roster) != 108 or manifest["source"]["distinct"] != 108:
        raise ValueError("FROZEN_ROSTER_SIZE")

    from opentelemetry.metrics import NoOpMeterProvider
    from opentelemetry.trace import NoOpTracerProvider
    from session_search.maxsim_index import MaxSimIndex
    from session_search.remote_user2 import RemoteUser2Encoder, load_tokenizer
    from session_search.semantic_transport import EmbeddingHTTPClient, QdrantHTTPTransport

    token = os.environ.get("SESSION_SEARCH_EXPERIMENT_078_EMBEDDING_TOKEN")
    if not token:
        raise ValueError("EMBEDDING_TOKEN_MISSING")
    encoder = RemoteUser2Encoder(
        EmbeddingHTTPClient(embedding_endpoint, token, timeout=90),
        load_tokenizer(tokenizer),
    )
    index = MaxSimIndex(
        QdrantHTTPTransport(qdrant_url, timeout=60),
        NoOpTracerProvider().get_tracer("experiment078"),
        NoOpMeterProvider().get_meter("experiment078"),
    )

    cases = []
    for panel_row in panel["selected"]:
        query, target_text = _load_case_texts(corpus, panel_row)
        target = panel_row["target_text_sha"]
        if roster.get(target) != target_text:
            raise ValueError("TARGET_NOT_IN_ROSTER")
        arms = {}
        for name, operator in (("bm25_or", "OR"), ("bm25_and", "AND")):
            order, elapsed = _timed(lambda op=operator, q=query: bm25_order(roster, q, op))
            arms[name] = _arm(order, target, sizes, elapsed)
        for name, recall in (("lexical_strict", False), ("lexical_recall", True)):
            order, elapsed = _timed(lambda r=recall, q=query: _lexical_order(corpus, q, recall=r))
            arms[name] = _arm(order, target, sizes, elapsed)
        vector, encode_ms = _timed(lambda q=query: encoder.encode([q], query=True)[0])
        semantic, search_ms = _timed(
            lambda v=vector: index.search(v, expected, manifest["generation"], limit=DEPTH)
        )
        order = [row["text_sha"] for row in semantic["candidates"]]
        arms["semantic_maxsim"] = _arm(
            order,
            target,
            sizes,
            encode_ms + search_ms,
            query_encode_ms=encode_ms,
            backend_search_ms=search_ms,
            winning_window=(
                next((row["winning_window"] for row in semantic["candidates"] if row["text_sha"] == target), None)
            ),
        )
        cases.append({
            "pair_key": panel_row["pair_key"],
            "language": panel_row["language"],
            "target_stratum": panel_row["target_stratum"],
            "query_text_sha": panel_row["query_text_sha"],
            "target_text_sha": target,
            "arms": arms,
        })

    private = {
        "schema": PRIVATE_RESULT_SCHEMA,
        "status": "MEASURED_MATCHED_ROSTER",
        "panel_status": panel["status"],
        "semantic_generation": manifest["generation"],
        "cases": cases,
    }
    _atomic_private_json(private_result, private)
    _private_file(private_result)
    readback = _read_json(private_result, 5_000_000)
    if readback != private:
        raise ValueError("PRIVATE_RESULT_READBACK")
    return _aggregate(cases, manifest)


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
    result = run(
        args.corpus,
        args.panel,
        args.manifest,
        args.tokenizer,
        args.embedding_endpoint,
        args.qdrant_url,
        args.private_result,
    )
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
