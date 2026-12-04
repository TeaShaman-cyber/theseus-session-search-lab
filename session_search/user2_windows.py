"""Versioned, bounded full-token document windows for offline USER2."""

from dataclasses import dataclass

from .local_semantic import RECIPE, require

WINDOW_RECIPE = RECIPE.removesuffix(":v1") + ":full-windows:overlap32:v1"
CAP = 512
OVERLAP = 32
BODY = 505
MAX_DOCUMENT_WINDOWS = 64
MAX_STREAM_WINDOWS = 256
MAX_REQUEST_WINDOWS = 128
MAX_DOCUMENTS = 8
MAX_INPUT_BYTES = 1048576


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    input_ids: tuple[int, ...]


def plan_windows(full, prefix, cls, sep):
    return _plan_windows(full, prefix, cls, sep, MAX_DOCUMENT_WINDOWS)


def _plan_windows(full, prefix, cls, sep, limit):
    """Slice the original token stream, never decode and retokenize fragments."""
    prefix = tuple(prefix)
    require(
        len(prefix) == 5
        and tuple(full[:6]) == (cls, *prefix)
        and len(full) >= 7
        and full[-1] == sep,
        "WINDOW_PREFIX",
    )
    length = len(full) - 7
    return tuple(
        Window(start, end, (cls, *prefix, *full[6 + start : 6 + end], sep))
        for start, end in body_intervals(length, limit=limit)
    )


def body_intervals(length, *, limit=MAX_STREAM_WINDOWS):
    require(type(length) is int and length >= 0, "WINDOW_TOKEN_COUNT")
    stride = BODY - OVERLAP
    count = 1 + (max(0, length - BODY) + stride - 1) // stride
    require(count <= limit, "WINDOW_DOCUMENT_BUDGET")
    return tuple((i * stride, min(i * stride + BODY, length)) for i in range(count))


def plan_documents(tokenizer, texts):
    return _plan_documents(tokenizer, texts, MAX_DOCUMENT_WINDOWS, MAX_REQUEST_WINDOWS)


def plan_stream_document(tokenizer, text):
    return _plan_documents(tokenizer, [text], MAX_STREAM_WINDOWS, MAX_STREAM_WINDOWS)[0]


def _plan_documents(tokenizer, texts, document_limit, request_limit):
    require(
        isinstance(texts, (list, tuple)) and 1 <= len(texts) <= MAX_DOCUMENTS,
        "WINDOW_REQUEST_SIZE",
    )
    require(
        all(
            isinstance(t, str) and t.strip() and len(t) <= MAX_INPUT_BYTES
            for t in texts
        ),
        "WINDOW_TEXT",
    )
    require(
        sum(len(t.encode("utf-8")) for t in texts) <= MAX_INPUT_BYTES,
        "WINDOW_INPUT_BYTES",
    )
    require(
        tokenizer.cls_token_id == 50281
        and tokenizer.sep_token_id == 50282
        and tokenizer.pad_token_id == 50283
        and tokenizer.truncation_side == "right"
        and tokenizer.padding_side == "right",
        "WINDOW_TOKENIZER",
    )
    prefix = tokenizer("search_document:", add_special_tokens=False)["input_ids"]
    plans = []
    count = 0
    for text in texts:
        full = tokenizer("search_document: " + text, truncation=False, verbose=False)[
            "input_ids"
        ]
        rows = _plan_windows(
            full, prefix, tokenizer.cls_token_id, tokenizer.sep_token_id, document_limit
        )
        count += len(rows)
        require(count <= request_limit, "WINDOW_REQUEST_BUDGET")
        plans.append(rows)
    return tuple(plans)
