"""Private-local retained-generation USER2 refresh cost probe for #412."""
from __future__ import annotations
import argparse, gc, json, platform, time
from pathlib import Path
from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.trace import NoOpTracerProvider
from session_search.embedding_service import EmbeddingService, MAX_BATCH
from session_search.local_semantic import RECIPE, vector_blob
from session_search.local_user2 import User2Encoder
from session_search.semantic_generation import capture_generation

SCHEMA = "theseus.session-search.experiment-042.v1"
SOURCE_COMMIT = "b2bc3775e6be7c7b051af284099755d5c82eaf92"

def timed(fn):
    started = time.monotonic()
    value = fn()
    return value, time.monotonic() - started

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--old-root", required=True)
    p.add_argument("--new-root", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--result", required=True)
    p.add_argument("--progress", required=True)
    a = p.parse_args()

    old, old_s = timed(lambda: capture_generation(a.old_root))
    old_keys = set(old.keys)
    old_receipt = old.receipt()
    del old
    gc.collect()

    new, new_s = timed(lambda: capture_generation(a.new_root))
    new_keys = set(new.keys)
    added_keys = new_keys - old_keys
    removed_keys = old_keys - new_keys
    added = [(k, t) for k, t in zip(new.keys, new.texts, strict=True) if k in added_keys]
    if len(added) != len(added_keys):
        raise ValueError("ADDED_ROSTER")
    if removed_keys:
        raise ValueError("REAL_REMOVALS_UNEXPECTED")

    tracer = NoOpTracerProvider().get_tracer("experiment-042")
    meter = NoOpMeterProvider().get_meter("experiment-042")
    service, model_load_s = timed(lambda: EmbeddingService(lambda: User2Encoder(a.model), tracer, meter))

    encoded = requests = byte_total = 0
    started = time.monotonic()
    for start in range(0, len(added), MAX_BATCH):
        page = added[start:start + MAX_BATCH]
        texts = [text for _, text in page]
        response = service.execute({"recipe": RECIPE, "kind": "document", "texts": texts})
        vectors = response["vectors"]
        if len(vectors) != len(page):
            raise ValueError("VECTOR_ROSTER")
        for (key, text), vector in zip(page, vectors, strict=True):
            byte_total += len(text.encode("utf-8"))
            vector_blob(vector)
        encoded += len(page)
        requests += 1
        if requests % 64 == 0 or encoded == len(added):
            Path(a.progress).write_text(json.dumps({
                "encoded": encoded, "total": len(added), "requests": requests,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }, sort_keys=True) + "\n")

    encode_s = time.monotonic() - started
    shared = len(old_keys & new_keys)
    old_summary = {
        "occurrences": old_receipt["occurrences"],
        "distinct": old_receipt["distinct"],
        "verification_level": old_receipt["verification_level"],
        "currentness": old_receipt["currentness"],
        "capture_seconds": round(old_s, 3),
    }
    new_receipt = new.receipt()
    new_summary = {
        "occurrences": new_receipt["occurrences"],
        "distinct": new_receipt["distinct"],
        "verification_level": new_receipt["verification_level"],
        "currentness": new_receipt["currentness"],
        "capture_seconds": round(new_s, 3),
    }
    result = {
        "schema": SCHEMA,
        "source_commit": SOURCE_COMMIT,
        "recipe": RECIPE,
        "private_local_only": True,
        "source_text_persisted": False,
        "vectors_persisted": False,
        "old": old_summary,
        "new": new_summary,
        "delta": {
            "shared_distinct": shared,
            "added_distinct": len(added_keys),
            "removed_distinct": len(removed_keys),
            "new_reuse_fraction": shared / len(new_keys),
            "new_encode_fraction": len(added_keys) / len(new_keys),
            "reuse_avoided_embeddings": shared,
        },
        "user2": {
            "python": platform.python_version(),
            "model_load_seconds": round(model_load_s, 3),
            "encoded_texts": encoded,
            "embedding_requests": requests,
            "encoded_utf8_bytes": byte_total,
            "encode_seconds": round(encode_s, 3),
            "texts_per_second": round(encoded / encode_s, 3),
        },
    }
    Path(a.result).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")

if __name__ == "__main__":
    main()
