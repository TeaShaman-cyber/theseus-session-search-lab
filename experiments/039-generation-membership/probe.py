"""Synthetic live Qdrant smoke for whole-generation qualification (#412)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider

from session_search.corpus_store import ingest_artifact
from session_search.local_semantic import RECIPE
from session_search.qdrant_index import QdrantIndex
from session_search.semantic_generation import qualify_generation


BASE = "https://qdrant.int.exe.xyz"
COLLECTION = "theseus-ss412-generation-039"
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


def key(text):
    return hashlib.sha256(text.encode()).hexdigest()


def basis(text):
    index = int(key(text), 16) % 384
    return [float(i == index) for i in range(384)]


def execute(request, *, traceparent=None):
    require(request["recipe"] == RECIPE, "RECIPE")
    require(request["kind"] == "document", "KIND")
    return {"recipe": RECIPE, "vectors": [basis(text) for text in request["texts"]]}


def run():
    before = inventory()
    require(COLLECTION not in before, "COLLECTION_ALREADY_EXISTS")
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

        index = QdrantIndex(
            transport,
            NoOpTracerProvider().get_tracer("experiment-039"),
            NoOpMeterProvider().get_meter("experiment-039"),
        )
        first_texts = [f"synthetic-{i:03}" for i in range(130)]
        second_texts = ["synthetic-005", "synthetic-129", "new-a", "new-b", "new-c"]

        with tempfile.TemporaryDirectory(prefix="ss412-generation-039-") as directory:
            root = Path(directory)
            corpus = root / "corpus"
            ingest_artifact(
                capture(root / "first.zip", "session-a", first_texts, "Synthetic A"),
                corpus,
            )
            first = qualify_generation(corpus, index, execute, batch_size=64)
            require(first["status"] == "READY", "FIRST_NOT_READY")
            require(
                (first["occurrences"], first["distinct"], first["encoded"], first["reused"])
                == (130, 130, 130, 0),
                "FIRST_COUNTS",
            )
            first_members = index.members(first["generation"])
            require(len(first_members) == 130, "FIRST_MEMBERS")

            ingest_artifact(
                capture(root / "second.zip", "session-b", second_texts, "Synthetic B"),
                corpus,
            )
            second = qualify_generation(corpus, index, execute, batch_size=128)
            require(second["status"] == "READY", "SECOND_NOT_READY")
            require(
                (second["occurrences"], second["distinct"], second["encoded"], second["reused"])
                == (135, 133, 3, 130),
                "SECOND_COUNTS",
            )
            second_members = index.members(second["generation"])
            require(len(second_members) == 133, "SECOND_MEMBERS")
            require(set(first_members).issubset(second_members), "REUSE_MEMBERSHIP")
            replay = qualify_generation(corpus, index, execute, batch_size=1)
            require(
                (replay["encoded"], replay["reused"], replay["distinct"]) == (0, 133, 133),
                "REPLAY_COUNTS",
            )
            total = api(P + "/points/count", {"exact": True})["count"]
            require(total == 133, "PHYSICAL_COUNT")

            result = {
                "schema": "theseus.session-search.experiment-039.v1",
                "source_commit": "8e9cf17496ccdd40aab849d62b130bcc8569e697",
                "recipe": RECIPE,
                "collection": COLLECTION,
                "synthetic_only": True,
                "first": {
                    k: first[k]
                    for k in (
                        "generation",
                        "occurrences",
                        "distinct",
                        "encoded",
                        "reused",
                        "batches",
                        "status",
                    )
                },
                "second": {
                    k: second[k]
                    for k in (
                        "generation",
                        "occurrences",
                        "distinct",
                        "encoded",
                        "reused",
                        "batches",
                        "status",
                    )
                },
                "replay": {
                    k: replay[k]
                    for k in ("generation", "distinct", "encoded", "reused", "batches", "status")
                },
                "first_members": len(first_members),
                "second_members": len(second_members),
                "physical_vectors": total,
                "scroll_pagination_exercised": len(second_members) > 128,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
            RESULT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    finally:
        if created and COLLECTION in inventory():
            require(api(P, method="DELETE") is True, "DELETE")
        after = inventory()
        require(after == before, "INVENTORY_NOT_RESTORED")

    require(result is not None, "NO_RESULT")
    result["cleanup_verified"] = True
    result["inventory_before"] = before
    result["inventory_after"] = after
    RESULT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    run()
