"""Process entrypoint for the Azure USER2 WSGI worker."""

import atexit
import os
from pathlib import Path
import re

from .embedding_http import EmbeddingApplication, _response
from .embedding_service import EmbeddingService
from .embedding_telemetry import telemetry_from_env
from .local_semantic import require
from .local_user2 import User2Encoder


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
        return app(environ, start_response)

    return serve
