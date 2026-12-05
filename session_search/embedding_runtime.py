"""Process entrypoint for the Azure USER2 WSGI worker."""

import atexit
import os
from pathlib import Path
import re

from .embedding_http import EmbeddingApplication, _response
from .embedding_service import EmbeddingService
from .embedding_telemetry import telemetry_from_env
from .local_semantic import RECIPE, require
from .maxsim_http import ROUTE as SEMANTIC_ROUTE, make_candidate_application
from .maxsim_index import MaxSimIndex
from .semantic_transport import QdrantHTTPTransport
from .strict_json import loads_strict
from .local_user2 import User2Encoder


def _semantic_application(env, service, telemetry):
    raw = env.get("SESSION_SEARCH_MAXSIM_BINDING_JSON")
    if raw is None:
        return None
    require(isinstance(raw, str) and len(raw.encode("utf-8")) <= 1048576,
            "MAXSIM_BINDING_CONFIG")
    binding = loads_strict(raw)
    require(isinstance(binding, dict) and set(binding) == {"manifest", "ready", "roster"},
            "MAXSIM_BINDING_CONFIG")
    token = env.get("SESSION_SEARCH_MAXSIM_TOKEN")
    key = env.get("SESSION_SEARCH_MAXSIM_READ_KEY")
    require(isinstance(key, str) and bool(key), "MAXSIM_READ_KEY_REQUIRED")
    index = MaxSimIndex(
        QdrantHTTPTransport(env.get("SESSION_SEARCH_MAXSIM_COLLECTION_URL"), api_key=key),
        telemetry.tracer, telemetry.meter,
    )

    def encode_query(query):
        return service.execute({"recipe": RECIPE, "kind": "query", "texts": [query]})["vectors"][0]

    return make_candidate_application(
        binding["manifest"], binding["ready"], binding["roster"],
        index, encode_query, token,
    )


def create_app(env=None):
    env = os.environ if env is None else env
    token = env.get("SESSION_SEARCH_EMBEDDING_TOKEN")
    model = env.get("SESSION_SEARCH_LOCAL_MODEL")
    require(
        isinstance(token, str) and re.fullmatch(r"[!-~]{32,256}", token),
        "CREDENTIAL_CONFIG",
    )
    require(isinstance(model, str) and bool(model), "MODEL_CONFIG")
    telemetry = telemetry_from_env(backend="azure")
    try:
        service = EmbeddingService(
            lambda: User2Encoder(Path(model)), telemetry.tracer, telemetry.meter
        )
        app = EmbeddingApplication(service.execute, token)
        semantic = _semantic_application(env, service, telemetry)
    except Exception:
        telemetry.shutdown()
        raise
    atexit.register(telemetry.shutdown)

    def serve(environ, start_response):
        # Only readiness is unauthenticated. No model or request data.
        if (
            environ.get("PATH_INFO") == "/health"
            and environ.get("REQUEST_METHOD") == "GET"
            and not environ.get("QUERY_STRING")
        ):
            return _response(start_response, 200, {"status": "READY"})
        if semantic is not None and environ.get("PATH_INFO") == SEMANTIC_ROUTE:
            return semantic(environ, start_response)
        return app(environ, start_response)

    return serve
