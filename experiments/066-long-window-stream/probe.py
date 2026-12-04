"""Offline synthetic long-document streaming and sampled independent score audit."""

import json
from pathlib import Path
import resource
import runpy
import sys
import time

from session_search.local_user2 import User2Encoder
from session_search.user2_windows import WINDOW_RECIPE, plan_stream_document

donor = runpy.run_path("experiments/064-user2-window-encoding/probe.py")
require, reference, independent_vector, dot = (
    donor[k] for k in ("require", "reference", "independent_vector", "dot")
)


def run(model):
    encoder = User2Encoder(model)
    tok = encoder.tokenizer
    # Public synthetic filler; choose a repeated unit giving the measured token scale.
    text = " ".join(["Report"] * 40020 + ["Preserve the archive."] + ["Review"] * 40030)
    full = tok("search_document: " + text, truncation=False, verbose=False)["input_ids"]
    prefix = tok("search_document:", add_special_tokens=False)["input_ids"]
    refs = reference(full, prefix, tok.cls_token_id, tok.sep_token_id)
    require(len(refs) == 170, "SYNTHETIC_WINDOW_COUNT")
    plan = plan_stream_document(tok, text)
    require([(w.start, w.end, list(w.input_ids)) for w in plan] == refs, "TOKEN_PARITY")
    q = encoder.encode(["Which instruction says to preserve the archive?"], query=True)[
        0
    ]
    samples = {0, 63, 64, 84, 127, 128, 169}
    batches = []
    original = encoder._encode_token_rows

    def bounded(rows):
        batches.append(len(rows))
        require(len(rows) <= 8, "INFERENCE_BATCH")
        return original(rows)

    encoder._encode_token_rows = bounded
    started = time.monotonic()
    recipe, stream = encoder.encode_window_stream(text)
    require(recipe == WINDOW_RECIPE and not batches, "ADMISSION")
    count = 0
    chosen = {}
    for window in stream:
        a, b, _ = refs[count]
        require((window["start"], window["end"]) == (a, b), "INTERVAL")
        if count in samples:
            chosen[count] = window["vector"]
        count += 1
    elapsed = time.monotonic() - started
    require(count == 170 and batches == [8] * 21 + [2], "STREAM_ROSTER")
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    max_component = max_score = 0.0
    for i, vector in chosen.items():
        expected = independent_vector(encoder, refs[i][2])
        max_component = max(
            max_component,
            max(abs(a - b) for a, b in zip(vector, expected, strict=True)),
        )
        max_score = max(max_score, abs(dot(q, vector) - dot(q, expected)))
    require(max(max_component, max_score) <= 1e-5, "NUMERIC_PARITY")
    # The old bounded multi-document API must still refuse this document.
    try:
        encoder.encode_windows([text])
    except ValueError as exc:
        require(str(exc) == "WINDOW_DOCUMENT_BUDGET", "LEGACY_BOUND")
    else:
        raise RuntimeError("LEGACY_BOUND")
    return {
        "status": "PASS",
        "scope": "synthetic-only actual pinned offline USER2",
        "body_tokens": len(full) - 7,
        "windows": count,
        "inference_batches": batches,
        "exact_token_interval_parity": True,
        "sampled_independent_windows": len(chosen),
        "max_sample_component_error": max_component,
        "max_sample_score_error": max_score,
        "stream_wall_s": round(elapsed, 6),
        "peak_rss_kib": peak,
        "legacy_document_cap_unchanged": True,
    }


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
