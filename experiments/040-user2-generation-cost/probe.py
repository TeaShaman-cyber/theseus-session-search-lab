"""Measure real USER2 refresh work across reusable generations (#412)."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
from pathlib import Path
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider

from session_search.corpus_store import ingest_artifact
from session_search.embedding_service import EmbeddingService
from session_search.local_semantic import RECIPE
from session_search.local_user2 import User2Encoder
from session_search.qdrant_index import QdrantIndex
from session_search.semantic_generation import qualify_generation


BASE = "https://qdrant.int.exe.xyz"
COLLECTION = "theseus-ss412-user2-generation-040"
P = "/collections/" + COLLECTION
RESULT = Path(__file__).with_name("result.json")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def require(ok, code):
    if not ok:
        raise ValueError(code)


def api(path, body=None, method=None):
    raw = None if body is None else json.dumps(
        body, separators=(",", ":"), allow_nan=False
    ).encode()
    require(raw is None or len(raw) <= 2_000_000, "REQUEST_BOUND")
    try:
        with build_opener(NoRedirect()).open(
            Request(
                BASE + path,
                data=raw,
                method=method,
                headers={"Content-Type": "application/json"},
            ),
            timeout=30,
        ) as response:
            payload = json.loads(response.read(4_000_001))
    except HTTPError as exc:
        detail = exc.read(2048).decode(errors="replace")
        raise ValueError(f"HTTP_{exc.code}:{detail}") from None
    require(payload.get("status") == "ok", "QDRANT_STATUS")
    return payload["result"]


def inventory():
    return sorted(item["name"] for item in api("/collections")["collections"])


def transport(method, path, body):
    return api(P + path, body, method)


def message(mid, text, create_time):
    return {
        "id": mid,
        "author": {"role": "user"},
        "create_time": create_time,
        "content": {"content_type": "text", "parts": [text]},
    }


def capture(path, session_id, texts, title):
    messages = [
        message(f"{session_id}-m{i:03}", text, float(i + 1))
        for i, text in enumerate(texts)
    ]
    payload = {
        "conversation_id": session_id,
        "title": title,
        "page_info": {"has_previous_page": False, "has_next_page": False},
        "messages": messages,
    }
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    member = "optional/conversation-1.bin"
    manifest = {
        "schema": "barn-doctor-export:v1",
        "files": [
            {
                "name": member,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        ],
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest, sort_keys=True))
        archive.writestr(member, data)
    return path


class CountedService:
    def __init__(self, service):
        self.service = service
        self.requests = 0
        self.texts = 0

    def snapshot(self):
        return self.requests, self.texts

    def delta(self, before):
        return self.requests - before[0], self.texts - before[1]

    def __call__(self, request, *, traceparent=None):
        self.requests += 1
        self.texts += len(request["texts"])
        return self.service.execute(request, traceparent=traceparent)


def timed(fn):
    start = time.monotonic()
    value = fn()
    return value, time.monotonic() - start


def run(model_path):
    before_inventory = inventory()
    require(COLLECTION not in before_inventory, "COLLECTION_ALREADY_EXISTS")
    created = False
    result = None
    started = time.monotonic()
    try:
        require(
            api(P, {"vectors": {"size": 384, "distance": "Dot"}}, "PUT") is True,
            "CREATE",
        )
        created = True
        index_result = api(
            P + "/index?wait=true",
            {"field_name": "generations", "field_schema": "keyword"},
            "PUT",
        )
        require(index_result.get("status") == "completed", "INDEX")

        tracers = NoOpTracerProvider()
        meters = NoOpMeterProvider()
        service, model_load_s = timed(
            lambda: EmbeddingService(
                lambda: User2Encoder(model_path),
                tracers.get_tracer("experiment-040"),
                meters.get_meter("experiment-040"),
            )
        )
        counted = CountedService(service)
        index = QdrantIndex(
            transport,
            tracers.get_tracer("experiment-040"),
            meters.get_meter("experiment-040"),
        )

        first_texts = [
            f"Synthetic USER2 refresh benchmark document number {i:03}."
            for i in range(130)
        ]
        second_texts = [
            first_texts[5],
            first_texts[129],
            "Synthetic USER2 refresh benchmark newly accepted alpha.",
            "Synthetic USER2 refresh benchmark newly accepted beta.",
            "Synthetic USER2 refresh benchmark newly accepted gamma.",
        ]

        with tempfile.TemporaryDirectory(prefix="ss412-user2-generation-040-") as directory:
            root = Path(directory)
            corpus = root / "corpus"
            ingest_artifact(
                capture(root / "first.zip", "session-a", first_texts, "Synthetic USER2 A"),
                corpus,
            )

            counter = counted.snapshot()
            first, first_s = timed(
                lambda: qualify_generation(corpus, index, counted, batch_size=64)
            )
            first_requests, first_text_count = counted.delta(counter)
            require(
                (first["occurrences"], first["distinct"], first["encoded"], first["reused"])
                == (130, 130, 130, 0),
                "FIRST_COUNTS",
            )
            require(first_text_count == 130, "FIRST_ENCODER_TEXTS")
            require(len(index.members(first["generation"])) == 130, "FIRST_MEMBERS")

            ingest_artifact(
                capture(root / "second.zip", "session-b", second_texts, "Synthetic USER2 B"),
                corpus,
            )

            counter = counted.snapshot()
            second, second_s = timed(
                lambda: qualify_generation(corpus, index, counted, batch_size=128)
            )
            second_requests, second_text_count = counted.delta(counter)
            require(
                (second["occurrences"], second["distinct"], second["encoded"], second["reused"])
                == (135, 133, 3, 130),
                "SECOND_COUNTS",
            )
            require(second_text_count == 3, "SECOND_ENCODER_TEXTS")
            require(len(index.members(second["generation"])) == 133, "SECOND_MEMBERS")

            counter = counted.snapshot()
            replay, replay_s = timed(
                lambda: qualify_generation(corpus, index, counted, batch_size=128)
            )
            replay_requests, replay_text_count = counted.delta(counter)
            require(
                (replay["encoded"], replay["reused"], replay["distinct"]) == (0, 133, 133),
                "REPLAY_COUNTS",
            )
            require((replay_requests, replay_text_count) == (0, 0), "REPLAY_ENCODER_CALL")

            total = api(P + "/points/count", {"exact": True})["count"]
            require(total == 133, "PHYSICAL_COUNT")
            require(first_requests > second_requests > replay_requests, "REQUEST_WORK_ORDER")

            result = {
                "schema": "theseus.session-search.experiment-040.v1",
                "source_commit": "8e9cf17496ccdd40aab849d62b130bcc8569e697",
                "recipe": RECIPE,
                "collection": COLLECTION,
                "synthetic_only": True,
                "runtime": {
                    "python": platform.python_version(),
                    "torch": importlib.metadata.version("torch"),
                    "transformers": importlib.metadata.version("transformers"),
                    "tokenizers": importlib.metadata.version("tokenizers"),
                    "opentelemetry_api": importlib.metadata.version("opentelemetry-api"),
                },
                "model_load_seconds": round(model_load_s, 3),
                "first": {
                    "wall_seconds": round(first_s, 3),
                    "occurrences": first["occurrences"],
                    "distinct": first["distinct"],
                    "encoded": first["encoded"],
                    "reused": first["reused"],
                    "embedding_requests": first_requests,
                    "embedding_texts": first_text_count,
                    "status": first["status"],
                },
                "refresh": {
                    "wall_seconds": round(second_s, 3),
                    "occurrences": second["occurrences"],
                    "distinct": second["distinct"],
                    "encoded": second["encoded"],
                    "reused": second["reused"],
                    "embedding_requests": second_requests,
                    "embedding_texts": second_text_count,
                    "full_rebuild_embeddings": second["distinct"],
                    "avoided_embeddings": second["distinct"] - second["encoded"],
                    "avoided_fraction": round(
                        (second["distinct"] - second["encoded"]) / second["distinct"], 6
                    ),
                    "status": second["status"],
                },
                "replay": {
                    "wall_seconds": round(replay_s, 3),
                    "distinct": replay["distinct"],
                    "encoded": replay["encoded"],
                    "reused": replay["reused"],
                    "embedding_requests": replay_requests,
                    "embedding_texts": replay_text_count,
                    "status": replay["status"],
                },
                "physical_vectors": total,
                "scroll_pagination_exercised": second["distinct"] > 128,
                "total_experiment_seconds": round(time.monotonic() - started, 3),
            }
            RESULT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    finally:
        if created and COLLECTION in inventory():
            require(api(P, method="DELETE") is True, "DELETE")
        after_inventory = inventory()
        require(after_inventory == before_inventory, "INVENTORY_NOT_RESTORED")

    require(result is not None, "NO_RESULT")
    result["cleanup_verified"] = True
    result["inventory_before"] = before_inventory
    result["inventory_after"] = after_inventory
    RESULT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    run(args.model.resolve(strict=True))
