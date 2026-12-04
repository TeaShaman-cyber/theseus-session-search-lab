"""Offline synthetic qualification against the frozen experiment 052–054 rule."""

import json
import math
from pathlib import Path
import resource
import sys
import time

from session_search.local_user2 import User2Encoder
from session_search.user2_windows import WINDOW_RECIPE, plan_documents

TOLERANCE = 1e-5


def require(ok, code):
    if not ok:
        raise RuntimeError(code)


def reference(full, prefix, cls, sep):
    # Frozen representation from experiment052: stop when final source token is covered.
    require(full[:6] == [cls, *prefix] and full[-1] == sep, "PREFIX")
    body = full[6:-1]
    result = []
    start = 0
    while True:
        end = min(start + 505, len(body))
        result.append((start, end, [cls, *prefix, *body[start:end], sep]))
        if end == len(body):
            return result
        start = end - 32


def independent_vector(encoder, ids):
    import numpy as np

    torch = encoder.torch
    x = torch.tensor([ids], dtype=torch.long)
    with torch.inference_mode():
        hidden = encoder.model(
            input_ids=x, attention_mask=torch.ones_like(x)
        ).last_hidden_state.numpy()
    mean = hidden.astype(np.float64).mean(axis=1)[0]
    return (mean / np.linalg.norm(mean)).astype(np.float32).tolist()


def dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b, strict=True))


def run(model):
    encoder = User2Encoder(model)
    tok = encoder.tokenizer
    texts = [
        "Короткое сообщение о проверке тестов.",
        "A short synthetic engineering note.",
        " ".join(
            ["The team reviewed the report."] * 80
            + ["The archive must be preserved."]
            + ["The next meeting was scheduled."] * 80
        ),
        " ".join(
            ["Команда проверила отчёт."] * 90
            + ["Сохранить архив, не удалять."]
            + ["Продолжить проверку после сборки."] * 90
        ),
        " ".join(["SQLite source identity and точная проверка."] * 140),
    ]
    queries = [
        "Which instruction says to preserve the archive?",
        "Какая инструкция требует сохранить архив?",
    ]
    prefix = tok("search_document:", add_special_tokens=False)["input_ids"]
    full = [
        tok("search_document: " + t, truncation=False, verbose=False)["input_ids"]
        for t in texts
    ]
    refs = [reference(x, prefix, tok.cls_token_id, tok.sep_token_id) for x in full]
    plans = plan_documents(tok, texts)
    require(
        all(
            [(w.start, w.end, list(w.input_ids)) for w in rows] == expected
            for rows, expected in zip(plans, refs, strict=True)
        ),
        "REFERENCE_WINDOW_PARITY",
    )
    heads = tok(
        ["search_document: " + t for t in texts], truncation=True, max_length=512
    )["input_ids"]
    require(
        all(list(rows[0].input_ids) == h for rows, h in zip(plans, heads, strict=True)),
        "HEAD_TOKEN_PARITY",
    )
    old_query = encoder.encode(queries, query=True)
    old_head = encoder.encode(texts, query=False)
    started = time.monotonic()
    result = encoder.encode_windows(texts)
    elapsed = time.monotonic() - started
    require(result["recipe"] == WINDOW_RECIPE, "RECIPE")
    require(encoder.encode(queries, query=True) == old_query, "QUERY_CHANGED")
    require(encoder.encode(texts, query=False) == old_head, "HEAD_CHANGED")
    groups = result["documents"]
    max_component = max_head = max_score = 0.0
    independent = []
    for group, expected, head in zip(groups, refs, old_head, strict=True):
        require(len(group) == len(expected), "WINDOW_ROSTER")
        vectors = []
        for record, (start, end, ids) in zip(group, expected, strict=True):
            require((record["start"], record["end"]) == (start, end), "INTERVAL")
            v = independent_vector(encoder, ids)
            vectors.append(v)
            max_component = max(
                max_component,
                max(abs(a - b) for a, b in zip(v, record["vector"], strict=True)),
            )
        independent.append(vectors)
        max_head = max(
            max_head,
            max(abs(a - b) for a, b in zip(head, group[0]["vector"], strict=True)),
        )
    ranks = 0
    for q in old_query:
        observed = [max(dot(q, w["vector"]) for w in group) for group in groups]
        expected = [max(dot(q, v) for v in group) for group in independent]
        max_score = max(
            max_score, max(abs(a - b) for a, b in zip(observed, expected, strict=True))
        )
        require(
            sorted(range(len(groups)), key=lambda i: (-observed[i], i))
            == sorted(range(len(groups)), key=lambda i: (-expected[i], i)),
            "GROUP_RANK_PARITY",
        )
        ranks += 1
    require(max(max_component, max_head, max_score) <= TOLERANCE, "NUMERIC_PARITY")
    return {
        "status": "PASS",
        "scope": "synthetic local actual pinned USER2; no retrieval quality claim",
        "recipe": WINDOW_RECIPE,
        "documents": len(texts),
        "body_tokens": sum(len(x) - 7 for x in full),
        "windows": sum(len(g) for g in groups),
        "window_counts": [len(g) for g in groups],
        "head_token_parity": True,
        "legacy_query_and_document_unchanged": True,
        "reference_window_parity": True,
        "independent_scalar_group_ranks": ranks,
        "max_component_error": max_component,
        "max_head_component_error": max_head,
        "max_group_score_error": max_score,
        "tolerance": TOLERANCE,
        "window_encode_wall_s": round(elapsed, 6),
        "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
