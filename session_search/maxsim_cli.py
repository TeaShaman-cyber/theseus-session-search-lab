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
from .maxsim_operator import refresh, search, _ready_expected
from .semantic_generation import capture_bound_generation, locked_recheck_generation
from .semantic_operator import _env, _existing_private_dir, _refresh_lock, _safe_error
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
    args = parser.parse_args(argv)
    try:
        corpus = resolve_corpus_root(args.corpus)
        receipt_dir = _env("SESSION_SEARCH_MAXSIM_RECEIPT_DIR")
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
