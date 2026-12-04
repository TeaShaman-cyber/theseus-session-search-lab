"""Versioned, bounded full-token document windows for offline USER2."""

from dataclasses import dataclass

from .local_semantic import RECIPE, require

WINDOW_RECIPE = RECIPE.removesuffix(":v1") + ":full-windows:overlap32:v1"
CAP = 512
OVERLAP = 32
BODY = 505
MAX_DOCUMENT_WINDOWS = 64
MAX_REQUEST_WINDOWS = 128
MAX_DOCUMENTS = 8
MAX_INPUT_BYTES = 1048576


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    input_ids: tuple[int, ...]


def plan_windows(full, prefix, cls, sep):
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
    stride = BODY - OVERLAP
    count = 1 + (max(0, length - BODY) + stride - 1) // stride
    require(count <= MAX_DOCUMENT_WINDOWS, "WINDOW_DOCUMENT_BUDGET")
    rows = []
    for i in range(count):
        start = i * stride
        end = min(start + BODY, length)
        rows.append(Window(start, end, (cls, *prefix, *full[6 + start : 6 + end], sep)))
    return tuple(rows)


def plan_documents(tokenizer, texts):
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
        rows = plan_windows(
            full, prefix, tokenizer.cls_token_id, tokenizer.sep_token_id
        )
        count += len(rows)
        require(count <= MAX_REQUEST_WINDOWS, "WINDOW_REQUEST_BUDGET")
        plans.append(rows)
    return tuple(plans)
