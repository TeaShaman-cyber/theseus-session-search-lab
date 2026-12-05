"""Fixed-source private HTTP boundary for the existing verified MaxSim operator.

Deployment, TLS, source scope and credentials remain operator-owned.
"""

import re

from .embedding_http import _authorized, _bounded_body, _json_media_type, _response
from .local_semantic import require
from .maxsim_operator import MAX_QUERY_CHARS, search, _ready_record
from .maxsim_manifest import validate_saved_manifest
from .maxsim_source_roster import SCHEMA as ROSTER_SCHEMA
from .semantic_generation import _digest
from .qdrant_index import MAX_SEARCH_CANDIDATES

ROUTE = "/v1/semantic-search"
MAX_BODY = 12 * MAX_QUERY_CHARS + 4096


def _checked_request(payload):
    require(
        isinstance(payload, dict) and set(payload) == {"query", "limit", "request_ref"},
        "REQUEST_SCHEMA",
    )
    query, limit, ref = payload["query"], payload["limit"], payload["request_ref"]
    require(
        isinstance(query, str) and query.strip() and len(query) <= MAX_QUERY_CHARS,
        "QUERY_INVALID",
    )
    require(
        type(limit) is int and 1 <= limit <= MAX_SEARCH_CANDIDATES,
        "RESULT_LIMIT_INVALID",
    )
    require(
        isinstance(ref, str) and re.fullmatch(r"[0-9a-f]{32}", ref),
        "REQUEST_REF_INVALID",
    )
    return payload


class MaxSimApplication:
    """One bounded search route; neither source nor credentials come from callers."""

    def __init__(self, execute, credential):
        require(
            isinstance(credential, str) and re.fullmatch(r"[!-~]{32,256}", credential),
            "CREDENTIAL_CONFIG",
        )
        self.execute = execute
        self._credential = credential.encode("ascii")

    def __call__(self, environ, start_response):
        status, payload = self._dispatch(environ)
        return _response(start_response, status, payload)

    def _dispatch(self, environ):
        if not _authorized(environ.get("HTTP_AUTHORIZATION", ""), self._credential):
            return 401, {"error": "UNAUTHORIZED"}
        if environ.get("PATH_INFO") != ROUTE:
            return 404, {"error": "NOT_FOUND"}
        if environ.get("REQUEST_METHOD") != "POST":
            return 405, {"error": "METHOD_NOT_ALLOWED"}
        if environ.get("QUERY_STRING") or environ.get("HTTP_TRANSFER_ENCODING"):
            return 400, {"error": "INVALID_REQUEST"}
        if not _json_media_type(environ.get("CONTENT_TYPE")):
            return 415, {"error": "UNSUPPORTED_MEDIA_TYPE"}
        try:
            payload = _checked_request(_bounded_body(environ, MAX_BODY))
        except OverflowError:
            return 413, {"error": "BODY_LIMIT"}
        except (ValueError, KeyError, RecursionError, OSError):
            return 400, {"error": "INVALID_REQUEST"}
        try:
            result = self.execute(payload)
            require(
                isinstance(result, dict)
                and result.get("request_ref") == payload["request_ref"],
                "RESPONSE_CORRELATION",
            )
            return 200, result
        except Exception:
            return 500, {"error": "SEMANTIC_SEARCH_FAILED"}


def make_application(
    corpus,
    receipt_dir,
    index,
    encoder,
    credential,
    *,
    max_occurrences=256,
    max_bytes=16384,
):
    def execute(payload):
        return search(
            corpus,
            receipt_dir,
            index,
            encoder,
            payload["query"],
            limit=payload["limit"],
            request_ref=payload["request_ref"],
            max_occurrences=max_occurrences,
            max_bytes=max_bytes,
        )

    return MaxSimApplication(execute, credential)


def make_candidate_application(manifest, ready, roster, index, encode_query, credential):
    """Reuse MaxSim verification without a source database in the HTTP worker."""
    generation = manifest["generation"]
    expected = validate_saved_manifest(manifest, generation)
    require(ready == _ready_record(manifest), "READY_RECEIPT_MISMATCH")
    require(
        isinstance(roster, dict)
        and roster.get("schema") == ROSTER_SCHEMA
        and roster.get("status") == "BOUND"
        and roster.get("maxsim_generation") == generation
        and roster.get("accepted_set_sha256") == manifest["source"]["accepted_set_sha256"]
        and roster.get("roster_sha256") == _digest({
            key: value for key, value in roster.items() if key != "roster_sha256"
        }),
        "SOURCE_ROSTER_MISMATCH",
    )
    by_key = roster["by_text_sha"]
    require(
        set(by_key) == set(expected)
        and all(isinstance(rows, list) and rows for rows in by_key.values())
        and sum(map(len, by_key.values())) == roster["occurrence_count"]
        == manifest["source"]["occurrences"],
        "SOURCE_ROSTER_INCOMPLETE",
    )

    def execute(payload):
        limit = payload["limit"]
        if expected:
            response = index.search(encode_query(payload["query"]), expected, generation, limit=limit)
            require(response["generation"] == generation, "GENERATION_MISMATCH")
            candidates = response["candidates"]
            require(len(candidates) == min(limit, len(expected)), "RESULT_ROSTER")
        else:
            require(index.members(expected, generation) == 0, "MEMBERSHIP_MISMATCH")
            candidates = []
        return {
            "request_ref": payload["request_ref"],
            "roster_sha256": roster["roster_sha256"],
            "maxsim_generation": generation,
            "neon_shards": roster["neon_shards"],
            "distinct": len(expected),
            "candidates": [
                {**candidate, "locators": by_key[candidate["text_sha"]]}
                for candidate in candidates
            ],
        }

    return MaxSimApplication(execute, credential)
