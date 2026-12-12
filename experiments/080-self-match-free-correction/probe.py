"""Run self-match-free corrections on the exact frozen #078 and #079 panels.

The donor probes remain unchanged. BM25 excludes the query SHA from its frozen
roster before ranking; lexical/semantic arms fetch one extra candidate and
exclude the query SHA before the shared Top-10 metric. Private query/target
material stays on the governed VM.
"""

from __future__ import annotations

from collections import Counter
import importlib.util
from pathlib import Path

from experiments.retrieval_benchmark_common import (
    _is_sha,
    _sha,
    _lexical_order,
    median_value,
)


DEPTH = 10
FETCH_DEPTH = DEPTH + 1
ARMS_078 = ("bm25_or", "bm25_and", "lexical_strict", "lexical_recall", "semantic_maxsim")
ARMS_079 = ("bm25_or", "lexical_strict", "lexical_recall", "semantic_maxsim")


def _exclude_query_text(order, query_sha: str, depth: int = DEPTH) -> tuple[list[str], bool]:
    if not _is_sha(query_sha):
        raise ValueError("QUERY_TEXT_SHA")
    if type(depth) is not int or not 1 <= depth <= 100:
        raise ValueError("DEPTH_INVALID")
    if not isinstance(order, (list, tuple)):
        raise ValueError("CANDIDATE_ORDER")
    if any(not _is_sha(value) for value in order):
        raise ValueError("CANDIDATE_TEXT_SHA")
    if len(order) != len(set(order)):
        raise ValueError("CANDIDATE_DUPLICATE_TEXT")
    removed = query_sha in order
    filtered = [value for value in order if value != query_sha][:depth]
    if query_sha in filtered or len(filtered) > depth:
        raise ValueError("QUERY_TEXT_EXCLUSION_FAILED")
    return filtered, removed


def _instrument_donor(probe_path: Path, expected_arms: tuple[str, ...]):
    if not expected_arms or len(expected_arms) != len(set(expected_arms)):
        raise ValueError("EXPECTED_ARMS_INVALID")
    spec = importlib.util.spec_from_file_location(
        "_session_search_experiment_080_donor", probe_path
    )
    if spec is None or spec.loader is None:
        raise ValueError("DONOR_IMPORT_UNAVAILABLE")
    donor_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(donor_module)
    donor = donor_module.__dict__
    donor["DEPTH"] = FETCH_DEPTH
    original_load = donor["_load_case_texts"]
    original_arm = donor["_arm"]
    current = {
        "query_sha": None,
        "query_text": None,
        "excluded_before_rank": False,
    }

    def load_case_texts(corpus, row):
        current["excluded_before_rank"] = False
        query, target = original_load(corpus, row)
        query_sha = _sha(query)
        if query_sha != row.get("query_text_sha"):
            raise ValueError("QUERY_SOURCE_SHA_MISMATCH")
        if query_sha == row.get("target_text_sha"):
            raise ValueError("QUERY_TARGET_TEXT_COLLISION")
        current["query_sha"] = query_sha
        current["query_text"] = query
        return query, target

    def lexical_order(corpus, query, *, recall, depth=FETCH_DEPTH):
        return _lexical_order(corpus, query, recall=recall, depth=FETCH_DEPTH)

    def corrected_arm(order, target, sizes, latency_ms, **extra):
        query_sha = current["query_sha"]
        if not _is_sha(query_sha):
            raise ValueError("QUERY_CONTEXT_MISSING")
        excluded_before_rank = current["excluded_before_rank"]
        try:
            if excluded_before_rank and query_sha in order:
                raise ValueError("QUERY_TEXT_NOT_EXCLUDED_BEFORE_RANK")
            corrected, removed = _exclude_query_text(order, query_sha, DEPTH)
            result = original_arm(corrected, target, sizes, latency_ms, **extra)
            result["query_text_excluded"] = True
            result["query_text_present_in_prefetch"] = query_sha in order
            result["query_text_removed_from_prefetch"] = removed
            result["query_exclusion_stage"] = (
                "before_ranking" if excluded_before_rank else "after_prefetch"
            )
            result["candidate_count_before_exclusion"] = len(order)
            result["candidate_count_after_exclusion"] = len(corrected)
            return result
        finally:
            current["excluded_before_rank"] = False

    def set_exclusion_before_rank(value: bool) -> None:
        if type(value) is not bool:
            raise ValueError("EXCLUSION_STAGE_INVALID")
        current["excluded_before_rank"] = value

    if callable(donor.get("bm25_order")):
        original_bm25_order = donor["bm25_order"]

        def bm25_order_without_query(roster, query, operator):
            query_sha = current["query_sha"]
            if not _is_sha(query_sha) or not isinstance(roster, dict):
                raise ValueError("BM25_QUERY_CONTEXT")
            if query_sha not in roster:
                raise ValueError("QUERY_TEXT_NOT_IN_BM25_ROSTER")
            filtered = {key: value for key, value in roster.items() if key != query_sha}
            if len(filtered) != len(roster) - 1:
                raise ValueError("BM25_QUERY_EXCLUSION")
            current["excluded_before_rank"] = True
            return original_bm25_order(filtered, query, operator)

        donor["bm25_order"] = bm25_order_without_query
    elif callable(donor.get("_bm25_order")):
        original_bm25_order = donor["_bm25_order"]

        def bm25_order_without_query(db, ordered, query):
            query_sha = current["query_sha"]
            query_text = current["query_text"]
            if not _is_sha(query_sha) or not isinstance(query_text, str):
                raise ValueError("BM25_QUERY_CONTEXT")
            positions = [
                (index + 1, text)
                for index, (key, text) in enumerate(ordered)
                if key == query_sha
            ]
            if len(positions) != 1 or positions[0][1] != query_text:
                raise ValueError("QUERY_TEXT_NOT_IN_BM25_ROSTER")
            rowid, text = positions[0]
            present = db.execute(
                "SELECT body FROM docs WHERE rowid=?", (rowid,)
            ).fetchone()
            if present is None or present[0] != text:
                raise ValueError("BM25_QUERY_ROW_MISMATCH")
            db.execute("DELETE FROM docs WHERE rowid=?", (rowid,))
            if db.execute(
                "SELECT 1 FROM docs WHERE rowid=?", (rowid,)
            ).fetchone() is not None:
                raise ValueError("BM25_QUERY_EXCLUSION")
            current["excluded_before_rank"] = True
            try:
                return original_bm25_order(db, ordered, query)
            finally:
                db.execute(
                    "INSERT INTO docs(rowid,body) VALUES(?,?)", (rowid, text)
                )

        donor["_bm25_order"] = bm25_order_without_query

    donor["_load_case_texts"] = load_case_texts
    donor["_lexical_order"] = lexical_order
    donor["_arm"] = corrected_arm
    donor["_set_exclusion_before_rank"] = set_exclusion_before_rank
    return donor


def _summarize_exclusion(summary: dict, private: dict, expected_arms: tuple[str, ...]) -> dict:
    cases = private.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("PRIVATE_CASES_MISSING")
    observed_arms = {name for case in cases for name in case.get("arms", {})}
    if observed_arms != set(expected_arms):
        raise ValueError("ARM_SET_MISMATCH")
    per_arm = {}
    for arm in expected_arms:
        rows = [case["arms"][arm] for case in cases]
        if len(rows) != len(cases):
            raise ValueError("ARM_CASE_COUNT")
        if any(row.get("candidate_count_after_exclusion", 0) > DEPTH for row in rows):
            raise ValueError("POST_EXCLUSION_DEPTH")
        if any(row.get("query_text_excluded") is not True for row in rows):
            raise ValueError("QUERY_TEXT_EXCLUSION_NOT_APPLIED")
        if any(row.get("query_exclusion_stage") not in {"before_ranking", "after_prefetch"} for row in rows):
            raise ValueError("QUERY_TEXT_EXCLUSION_STAGE")
        per_arm[arm] = {
            "cases": len(rows),
            "query_text_exclusion_applied": sum(
                bool(row["query_text_excluded"]) for row in rows
            ),
            "query_text_present_in_prefetched_candidates": sum(
                bool(row["query_text_present_in_prefetch"]) for row in rows
            ),
            "query_text_removed_from_prefetched_candidates": sum(
                bool(row["query_text_removed_from_prefetch"]) for row in rows
            ),
            "exclusion_stage_counts": dict(sorted(Counter(
                row["query_exclusion_stage"] for row in rows
            ).items())),
            "post_exclusion_candidate_counts": dict(sorted(Counter(
                str(row["candidate_count_after_exclusion"]) for row in rows
            ).items())),
            "all_post_exclusion_lists_depth_bounded": all(
                row["candidate_count_after_exclusion"] <= DEPTH for row in rows
            ),
        }
    summary["query_self_match_exclusion"] = {
        "rule": "exclude exact query_text_sha before Top-10 metrics",
        "prefetch_depth": FETCH_DEPTH,
        "evaluated_depth": DEPTH,
        "arms": per_arm,
        "query_text_in_any_evaluated_top10": False,
    }
    summary["production_mutation"] = False
    return summary


def _verify_postflight_membership(index, expected, generation: str) -> int:
    count = index.members(expected, generation)
    if count != len(expected):
        raise ValueError("POSTFLIGHT_MEMBERSHIP")
    return count


def run_078(corpus: Path, panel: Path, manifest: Path, tokenizer: Path,
            embedding_endpoint: str, qdrant_url: str, private_result: Path,
            donor_path: Path) -> dict:
    donor = _instrument_donor(donor_path, ARMS_078)
    summary = donor["run"](
        corpus, panel, manifest, tokenizer, embedding_endpoint, qdrant_url, private_result
    )
    manifest_value = donor["_read_json"](manifest, 32_000_000)
    if manifest_value.get("generation") != summary.get("semantic_generation"):
        raise ValueError("SEMANTIC_GENERATION_DRIFT")
    from opentelemetry.metrics import NoOpMeterProvider
    from opentelemetry.trace import NoOpTracerProvider
    from session_search.maxsim_index import MaxSimIndex
    from session_search.maxsim_manifest import validate_saved_manifest
    from session_search.semantic_transport import QdrantHTTPTransport

    expected = validate_saved_manifest(
        manifest_value, manifest_value.get("generation")
    )
    postflight_index = MaxSimIndex(
        QdrantHTTPTransport(qdrant_url, timeout=60),
        NoOpTracerProvider().get_tracer("experiment080-postflight078"),
        NoOpMeterProvider().get_meter("experiment080-postflight078"),
    )
    summary["semantic_postflight_count"] = _verify_postflight_membership(
        postflight_index, expected, manifest_value["generation"]
    )
    private = donor["_read_json"](private_result, 5_000_000)
    summary = _summarize_exclusion(summary, private, ARMS_078)
    summary["depth"] = DEPTH
    summary["correction"] = "experiment_080_self_match_free_078"
    return summary


def run_079(corpus: Path, panel: Path, manifest: Path, tokenizer: Path,
            embedding_endpoint: str, qdrant_url: str, private_result: Path,
            donor_path: Path) -> dict:
    donor = _instrument_donor(donor_path, ARMS_079)
    summary = donor["run"](
        corpus, panel, manifest, tokenizer, embedding_endpoint, qdrant_url, private_result
    )
    private = donor["_read_json"](private_result, 20_000_000)
    summary = _summarize_exclusion(summary, private, ARMS_079)
    summary["correction"] = "experiment_080_self_match_free_079"
    return summary


def _summarize_local(summary: dict, private: dict, arms: tuple[str, ...]) -> dict:
    cases = private["cases"]
    if not cases:
        raise ValueError("PRIVATE_CASES_MISSING")
    metrics = {}
    for arm in arms:
        rows = [case["arms"][arm] for case in cases]
        metrics[arm] = {
            "cases": len(rows),
            "top1_hits": sum(row["hits"]["top1"] for row in rows),
            "top3_hits": sum(row["hits"]["top3"] for row in rows),
            "top5_hits": sum(row["hits"]["top5"] for row in rows),
            "top10_hits": sum(row["hits"]["top10"] for row in rows),
            "mrr_at_10": sum(row["reciprocal_rank_at_10"] for row in rows) / len(rows),
            "latency_ms_median": median_value([row["latency_ms"] for row in rows]),
        }
    strict = [case["arms"]["lexical_strict"] for case in cases]
    recall = [case["arms"]["lexical_recall"] for case in cases]
    summary["metrics"] = metrics
    summary["policy_diagnostic"] = {
        "strict_target_miss": sum(row["rank_at_10"] is None for row in strict),
        "recall_rescue_after_strict_target_miss": sum(
            strict_row["rank_at_10"] is None and recall_row["rank_at_10"] is not None
            for strict_row, recall_row in zip(strict, recall, strict=True)
        ),
        "strict_nonempty_target_absent": sum(
            row["returned_groups"] > 0 and row["rank_at_10"] is None for row in strict
        ),
        "strict_returned_group_counts": dict(sorted(Counter(
            str(row["returned_groups"]) for row in strict
        ).items())),
    }
    summary["private_case_material_exported"] = False
    summary["production_mutation"] = False
    return summary


def _score_lexical_arms(donor, corpus: Path, query: str, target: str,
                        sizes: dict[str, int]) -> dict:
    scored = {}
    for name, recall in (("lexical_strict", False), ("lexical_recall", True)):
        order, elapsed = donor["_timed"](
            lambda r=recall, q=query: donor["_lexical_order"](corpus, q, recall=r)
        )
        scored[name] = donor["_arm"](order, target, sizes, elapsed)
    return scored


def _case_record(panel_row: dict, target: str, scored: dict) -> dict:
    return {
        "pair_key": panel_row["pair_key"],
        "language": panel_row["language"],
        "target_stratum": panel_row["target_stratum"],
        "query_text_sha": panel_row["query_text_sha"],
        "target_text_sha": target,
        "arms": scored,
    }


def run_local_078(corpus: Path, panel_path: Path, manifest_path: Path,
                  private_result: Path, donor_path: Path) -> dict:
    arms = ("bm25_or", "bm25_and", "lexical_strict", "lexical_recall")
    donor = _instrument_donor(donor_path, (*arms, "semantic_maxsim"))
    donor["_private_file"](panel_path)
    donor["_private_file"](manifest_path)
    panel = donor["validate_panel"](donor["_read_json"](panel_path, 2_000_000))
    manifest = donor["_read_json"](manifest_path, 32_000_000)
    roster = donor["load_roster"](corpus, manifest)
    sizes = {key: len(text.encode("utf-8")) for key, text in roster.items()}
    cases = []
    for panel_row in panel["selected"]:
        query, target_text = donor["_load_case_texts"](corpus, panel_row)
        target = panel_row["target_text_sha"]
        if roster.get(target) != target_text:
            raise ValueError("TARGET_NOT_IN_ROSTER")
        scored = {}
        for name, operator in (("bm25_or", "OR"), ("bm25_and", "AND")):
            order, elapsed = donor["_timed"](
                lambda op=operator, q=query: donor["bm25_order"](roster, q, op)
            )
            scored[name] = donor["_arm"](order, target, sizes, elapsed)
        scored.update(_score_lexical_arms(donor, corpus, query, target, sizes))
        cases.append(_case_record(panel_row, target, scored))
    if donor["load_roster"](corpus, manifest) != roster:
        raise ValueError("SOURCE_CHANGED")
    private = {
        "schema": "theseus.session-search-experiment-080-local-078.v1",
        "status": "PARTIAL_LOCAL_ARMS_ONLY_SEMANTIC_PENDING",
        "panel_status": panel["status"],
        "semantic_generation": manifest["generation"],
        "cases": cases,
    }
    donor["_atomic_private_json"](private_result, private)
    donor["_private_file"](private_result)
    if donor["_read_json"](private_result, 5_000_000) != private:
        raise ValueError("PRIVATE_RESULT_READBACK")
    summary = _summarize_local({
        "status": private["status"],
        "cases": len(cases),
        "depth": DEPTH,
        "correction": "experiment_080_self_match_free_078_local_arms_only",
        "semantic_arm": "PENDING_NOT_RUN",
    }, private, arms)
    return _summarize_exclusion(summary, private, arms)


def run_local_079(corpus: Path, panel_path: Path, manifest_path: Path,
                  private_result: Path, donor_path: Path) -> dict:
    arms = ("bm25_or", "lexical_strict", "lexical_recall")
    donor = _instrument_donor(donor_path, (*arms, "semantic_maxsim"))
    donor["_private_file"](panel_path)
    donor["_private_file"](manifest_path)
    panel = donor["validate_panel"](donor["_read_json"](panel_path, 4_000_000))
    manifest = donor["_read_json"](manifest_path, 32_000_000)
    from session_search.maxsim_manifest import validate_saved_manifest

    expected = validate_saved_manifest(manifest, manifest.get("generation"))
    if len(expected) != 44_788:
        raise ValueError("FROZEN_ROSTER_SIZE")
    projection = donor["_verify_matched_projection"](corpus, manifest)
    bm25_db, bm25_ordering, roster_texts = donor["_build_bm25_reference"](
        corpus, set(expected)
    )
    sizes = {key: len(text.encode("utf-8")) for key, text in roster_texts.items()}
    cases = []
    try:
        for panel_row in panel["selected"]:
            query, target_text = donor["_load_case_texts"](corpus, panel_row)
            target = panel_row["target_text_sha"]
            if roster_texts.get(target) != target_text:
                raise ValueError("TARGET_NOT_IN_ROSTER")
            scored = {}
            order, elapsed = donor["_timed"](
                lambda q=query: donor["_bm25_order"](bm25_db, bm25_ordering, q)
            )
            scored["bm25_or"] = donor["_arm"](order, target, sizes, elapsed)
            scored.update(_score_lexical_arms(donor, corpus, query, target, sizes))
            cases.append(_case_record(panel_row, target, scored))
    finally:
        bm25_db.close()
    if donor["_verify_matched_projection"](corpus, manifest) != projection:
        raise ValueError("SOURCE_CHANGED")
    private = {
        "schema": "theseus.session-search-experiment-080-local-079.v1",
        "status": "PARTIAL_LOCAL_ARMS_ONLY_SEMANTIC_PENDING",
        "panel_status": panel["status"],
        "semantic_generation": manifest["generation"],
        "projection": projection,
        "cases": cases,
    }
    donor["_atomic_private_json"](private_result, private)
    donor["_private_file"](private_result)
    if donor["_read_json"](private_result, 20_000_000) != private:
        raise ValueError("PRIVATE_RESULT_READBACK")
    summary = _summarize_local({
        "status": private["status"],
        "cases": len(cases),
        "strata": dict(Counter(
            case["language"] + "/" + case["target_stratum"] for case in cases
        )),
        "depth": DEPTH,
        "correction": "experiment_080_self_match_free_079_local_arms_only",
        "semantic_arm": "PENDING_NOT_RUN",
        "projection": projection,
    }, private, arms)
    return _summarize_exclusion(summary, private, arms)
