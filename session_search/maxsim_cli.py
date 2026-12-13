"""Explicit operator CLI for the private MaxSim pilot."""

import argparse
import json
import os
from pathlib import Path
import sys

from opentelemetry import metrics, trace

from .corpus_store import resolve_corpus_root
from .local_semantic import require
from .maxsim_index import MaxSimIndex
from .maxsim_dispatch import dispatch_refresh
from .maxsim_cloud_refresh import compare_plans, prepare_plan_from_corpus, stage_from_neon, validate_plan
from .maxsim_manifest import MAX_BYTES, _read
from .maxsim_neon_job import run_job
from .maxsim_neon_metadata import NeonMetadata
from .neon_text_source import NeonTextSource
from .router_text_source import RouterTextSource
from .maxsim_operator import refresh, search, _ready_expected
from .semantic_generation import _digest, capture_bound_generation, locked_recheck_generation
from .semantic_operator import (
    _env, _existing_private_dir, _private_dir, _publish_immutable_record, _refresh_lock, _safe_error,
)
from .semantic_transport import QdrantHTTPTransport

SCOPE = "session_search.maxsim_operator"


def _index_from_env():
    return MaxSimIndex(
        QdrantHTTPTransport(
            _env("SESSION_SEARCH_MAXSIM_COLLECTION_URL"),
            api_key=os.environ.get("SESSION_SEARCH_MAXSIM_API_KEY") or None,
        ),
        trace.get_tracer(SCOPE),
        metrics.get_meter(SCOPE),
    )


def _encoder_from_env():
    backend = os.environ.get("SESSION_SEARCH_EMBEDDING_MODE", "local")
    require(backend in ("http", "local"), "ENCODER_BACKEND_INVALID")
    if backend == "http":
        from .remote_user2 import RemoteUser2Encoder, load_tokenizer
        from .semantic_transport import EmbeddingHTTPClient

        return RemoteUser2Encoder(
            EmbeddingHTTPClient(
                _env("SESSION_SEARCH_EMBEDDING_URL"),
                _env("SESSION_SEARCH_EMBEDDING_TOKEN"),
            ),
            load_tokenizer(Path(_env("SESSION_SEARCH_TOKENIZER_DIR")).expanduser()),
        )
    from .local_user2 import User2Encoder

    return User2Encoder(
        Path(_env("SESSION_SEARCH_LOCAL_MODEL")).expanduser().resolve(strict=True)
    )


def status(corpus, receipt_dir, index, *, provider=None):
    directory = _existing_private_dir(receipt_dir, corpus)
    require(directory is not None, "READY_RECEIPT_MISSING")
    with _refresh_lock(directory):
        plan, witness = capture_bound_generation(corpus, provider=provider)
        expected, generation = _ready_expected(directory, plan)
        require(
            index.members(expected, generation) == len(expected), "MEMBERSHIP_MISMATCH"
        )
        with locked_recheck_generation(corpus, plan, witness, provider=provider):
            return {
                "status": "READY",
                **({"provider": provider} if provider is not None else {}),
                "distinct": len(expected),
                "occurrences": plan.occurrences,
                "verification_level": "metadata_roster",
                "currentness": plan.receipt()["currentness"],
            }


def _cloud_readers(pins):
    return {
        name: NeonTextSource(
            _env("SESSION_SEARCH_NEON_SOURCE_" + name.upper().replace("-", "_")),
            shard_id=name, generation=pin["generation_id"], provider=pin["provider"],
        )
        for name, pin in pins.items()
    }


def _require_cloud_encoder(args):
    require(args.corpus is None, "CLOUD_STAGE_NO_CORPUS")
    require(os.environ.get("SESSION_SEARCH_EMBEDDING_MODE", "local") == "local",
            "CLOUD_STAGE_LOCAL_ENCODER_REQUIRED")


def _cloud_stage(args, receipt_dir):
    _require_cloud_encoder(args)
    path = Path(args.source_plan).expanduser().absolute()
    doc = _read(path)
    _, pins, _ = validate_plan(doc, args.plan_sha256)
    return stage_from_neon(
        doc, args.plan_sha256, _cloud_readers(pins), path.parent, receipt_dir,
        _index_from_env(), _encoder_from_env(),
        previous_generation=os.environ.get("SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION") or None,
        max_batches=args.max_batches,
    )


def _prepare_cloud_plan(args):
    """Owner-side preparation only: no backend connection or dispatch."""
    require(bool(args.corpus), "CLOUD_PREPARE_EXPLICIT_CORPUS")
    corpus = resolve_corpus_root(args.corpus)
    catalog = _read(Path(args.ready_catalog).expanduser().absolute())
    require(isinstance(catalog, dict) and set(catalog) == {"shards"}
            and isinstance(catalog["shards"], list), "CLOUD_PREPARE_CATALOG")
    require(_digest(catalog) == args.catalog_sha256, "CLOUD_PREPARE_CATALOG_DIGEST")
    previous = _read(Path(args.previous_plan).expanduser().absolute())
    validate_plan(previous, args.previous_plan_sha256)
    bundles = {}
    for value in args.bundle:
        shard, sep, path = value.partition("=")
        require(bool(shard and sep and path) and shard not in bundles, "CLOUD_PREPARE_BUNDLE")
        bundles[shard] = Path(path).expanduser().absolute()
    doc = prepare_plan_from_corpus(corpus, catalog["shards"], bundles)
    delta = compare_plans(doc, doc["plan_sha256"], previous, args.previous_plan_sha256)
    directory = _private_dir(args.output_dir, corpus)
    destination = directory / f"maxsim-plan-{doc['generation']}.json"
    created = _publish_immutable_record(directory, destination, doc, _read, max_bytes=MAX_BYTES)
    return {
        **delta, "generation": doc["generation"], "plan_sha256": doc["plan_sha256"],
        "previous_generation": previous["generation"], "plan_created": created,
    }


def _neon_job(args, *, previous_generation=None):
    _require_cloud_encoder(args)
    store = NeonMetadata(
        _env("SESSION_SEARCH_MAXSIM_METADATA_URI"),
        _env("SESSION_SEARCH_MAXSIM_METADATA_DATABASE"),
    )
    reuse: dict = {}
    if args.skip_ready:
        reuse["skip_ready"] = True
    if getattr(args, "skip_staged", False):
        reuse["skip_staged"] = True
    if args.reuse_generation is not None or args.reuse_plan_sha256 is not None:
        require(args.reuse_generation is not None and args.reuse_plan_sha256 is not None,
                "CLOUD_REUSE_SELECTOR")
        reuse["reuse_checkpoint"] = (args.reuse_generation, args.reuse_plan_sha256)

    if args.local_source_corpus is not None:
        reuse["local_corpus"] = Path(args.local_source_corpus).expanduser().resolve(strict=True)

    def readers(pins):
        endpoint = _env("SESSION_SEARCH_INDEX_SOURCE_URL")
        token = _env("SESSION_SEARCH_INDEX_SOURCE_TOKEN")
        return {
            name: RouterTextSource(endpoint, token, plan_sha=args.plan_sha256,
                                   shard_id=name, generation=pin["generation_id"],
                                   provider=pin["provider"])
            for name, pin in pins.items()
        }

    return run_job(
        store, args.generation, args.plan_sha256, readers,
        _index_from_env, _encoder_from_env,
        previous_generation=previous_generation or os.environ.get(
            "SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION") or None,
        max_batches=args.max_batches, **reuse,
    )


def _dispatch_refresh(args):
    _require_cloud_encoder(args)
    target = _read(Path(args.source_plan).expanduser().absolute())
    previous = _read(Path(args.previous_plan).expanduser().absolute())
    observed = _read(Path(args.owner_observation).expanduser().absolute())
    require(_digest(observed) == args.observation_sha256, "DISPATCH_OBSERVATION_DIGEST")

    def launch(generation, plan_sha, prior_generation, max_batches):
        job = argparse.Namespace(
            corpus=None, generation=generation, plan_sha256=plan_sha,
            max_batches=max_batches, reuse_generation=None, reuse_plan_sha256=None,
            local_source_corpus=args.local_source_corpus, skip_ready=True, skip_staged=True,
        )
        return _neon_job(job, previous_generation=prior_generation)

    return dispatch_refresh(target, args.plan_sha256, previous, args.previous_plan_sha256,
                            observed, launch, max_batches=args.max_batches)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Private opt-in MaxSim operator.")
    parser.add_argument("--corpus")
    sub = parser.add_subparsers(dest="command", required=True)
    refresh_parser = sub.add_parser("refresh")
    refresh_parser.add_argument("--provider", choices=("chatgpt", "deepseek", "gemini", "xai"))
    refresh_parser.add_argument("--max-batches", type=int)
    status_parser = sub.add_parser("status")
    status_parser.add_argument("--provider", choices=("chatgpt", "deepseek", "gemini", "xai"))
    query_parser = sub.add_parser("search")
    query_parser.add_argument("--limit", type=int, default=8)
    query_parser.add_argument("--max-occurrences", type=int, default=256)
    query_parser.add_argument("--max-bytes", type=int, default=16384)
    cloud_parser = sub.add_parser("cloud-stage")
    cloud_parser.add_argument("--source-plan", required=True)
    cloud_parser.add_argument("--plan-sha256", required=True)
    cloud_parser.add_argument("--max-batches", type=int)
    delta_parser = sub.add_parser("cloud-plan-delta")
    delta_parser.add_argument("--source-plan", required=True)
    delta_parser.add_argument("--plan-sha256", required=True)
    delta_parser.add_argument("--previous-plan", required=True)
    delta_parser.add_argument("--previous-plan-sha256", required=True)
    prepare_parser = sub.add_parser("cloud-plan-prepare")
    prepare_parser.add_argument("--ready-catalog", required=True)
    prepare_parser.add_argument("--catalog-sha256", required=True)
    prepare_parser.add_argument("--bundle", action="append", required=True, metavar="SHARD=PATH")
    prepare_parser.add_argument("--previous-plan", required=True)
    prepare_parser.add_argument("--previous-plan-sha256", required=True)
    prepare_parser.add_argument("--output-dir", required=True)
    dispatch_parser = sub.add_parser("cloud-refresh-neon")
    dispatch_parser.add_argument("--source-plan", required=True)
    dispatch_parser.add_argument("--plan-sha256", required=True)
    dispatch_parser.add_argument("--previous-plan", required=True)
    dispatch_parser.add_argument("--previous-plan-sha256", required=True)
    dispatch_parser.add_argument("--owner-observation", required=True)
    dispatch_parser.add_argument("--observation-sha256", required=True)
    dispatch_parser.add_argument("--max-batches", required=True, type=int)
    dispatch_parser.add_argument("--local-source-corpus")
    job_parser = sub.add_parser("cloud-stage-neon")
    job_parser.add_argument("--generation", required=True)
    job_parser.add_argument("--plan-sha256", required=True)
    job_parser.add_argument("--max-batches", required=True, type=int)
    job_parser.add_argument("--skip-ready", action="store_true",
                            help="Return matching immutable READY receipt without restaging; not a health check")
    job_parser.add_argument("--reuse-generation")
    job_parser.add_argument("--reuse-plan-sha256")
    job_parser.add_argument("--local-source-corpus", help="Explicit accepted local corpus matching the full bound plan")
    args = parser.parse_args(argv)
    try:
        if args.command == "cloud-plan-prepare":
            result = _prepare_cloud_plan(args)
        elif args.command == "cloud-plan-delta":
            require(args.corpus is None, "CLOUD_STAGE_NO_CORPUS")
            result = compare_plans(
                _read(Path(args.source_plan).expanduser().absolute()), args.plan_sha256,
                _read(Path(args.previous_plan).expanduser().absolute()), args.previous_plan_sha256,
            )
        elif args.command == "cloud-refresh-neon":
            result = _dispatch_refresh(args)
        elif args.command == "cloud-stage-neon":
            result = _neon_job(args)
        elif args.command == "cloud-stage":
            receipt_dir = _env("SESSION_SEARCH_MAXSIM_RECEIPT_DIR")
            result = _cloud_stage(args, receipt_dir)
        else:
            receipt_dir = _env("SESSION_SEARCH_MAXSIM_RECEIPT_DIR")
            corpus = resolve_corpus_root(args.corpus)
            if args.command == "search":
                query = sys.stdin.read(8193)
                require(query.strip() and len(query) <= 8192, "QUERY_INVALID")
                result = search(
                    corpus,
                    receipt_dir,
                    _index_from_env(),
                    _encoder_from_env(),
                    query,
                    limit=args.limit,
                    max_occurrences=args.max_occurrences,
                    max_bytes=args.max_bytes,
                )
            elif args.command == "status":
                result = status(corpus, receipt_dir, _index_from_env(), provider=args.provider)
            else:
                result = refresh(
                    corpus,
                    receipt_dir,
                    _index_from_env(),
                    _encoder_from_env(),
                    provider=args.provider, max_batches=args.max_batches,
                    previous_generation=os.environ.get(
                        "SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION"
                    )
                    or None,
                )
    except Exception as exc:
        print("MAXSIM_OPERATOR_FAILED:" + _safe_error(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
