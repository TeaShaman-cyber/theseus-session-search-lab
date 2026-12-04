"""Pure content-addressed MaxSim document and membership verification."""

from dataclasses import dataclass
import hashlib
import math
import uuid

from .local_semantic import require, vector_blob
from .qdrant_index import MAX_GENERATIONS, canonical, checked_generation, checked_key
from .user2_windows import WINDOW_RECIPE, body_intervals, plan_stream_document

SCORE_TOLERANCE = 1e-5


@dataclass(frozen=True)
class DocumentSpec:
    """Trusted source identity, derived from complete tokenization."""

    text_sha: str
    token_count: int

    def __post_init__(self):
        checked_key(self.text_sha)
        body_intervals(self.token_count)

    @classmethod
    def from_text(cls, tokenizer, text):
        plan = plan_stream_document(tokenizer, text)
        return cls(hashlib.sha256(text.encode("utf-8")).hexdigest(), plan[-1].end)

    @property
    def intervals(self):
        return body_intervals(self.token_count)


@dataclass(frozen=True)
class MatrixIdentity:
    """Expected identity from independently trusted encoded content."""

    spec: DocumentSpec
    matrix_sha: str

    def __post_init__(self):
        checked_key(self.matrix_sha)


def matrix_point_id(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, WINDOW_RECIPE + "\0" + checked_key(key)))


def _matrix_digest(matrix):
    digest = hashlib.sha256()
    for vector in matrix:
        digest.update(vector_blob(vector))
    return digest.hexdigest()


def build_point(spec, windows, generation, *, recipe):
    """Consume a complete stream; no point returned on partial encoding."""
    require(recipe == WINDOW_RECIPE, "RECIPE_MISMATCH")
    checked_generation(generation)
    matrix = []
    remaining = iter(windows)
    for start, end in spec.intervals:
        row = next(remaining, None)
        if not isinstance(row, dict):
            raise ValueError("WINDOW_ROSTER")
        require(
            type(row.get("start")) is int
            and type(row.get("end")) is int
            and (row["start"], row["end"]) == (start, end),
            "WINDOW_ROSTER",
        )
        matrix.append(canonical(row.get("vector")))
    sentinel = object()
    require(next(remaining, sentinel) is sentinel, "WINDOW_ROSTER")
    identity = MatrixIdentity(spec, _matrix_digest(matrix))
    payload = {
        "recipe": WINDOW_RECIPE,
        "text_sha": spec.text_sha,
        "token_count": spec.token_count,
        "matrix_sha": identity.matrix_sha,
        "generations": [generation],
    }
    return {
        "id": matrix_point_id(spec.text_sha),
        "payload": payload,
        "vector": matrix,
    }, identity


def _check_payload(row, expected, generation):
    require(
        isinstance(row, dict) and isinstance(row.get("payload"), dict), "POINT_SCHEMA"
    )
    payload = row["payload"]
    require(
        set(payload)
        == {"recipe", "text_sha", "token_count", "matrix_sha", "generations"},
        "PAYLOAD_SCHEMA",
    )
    spec = expected.spec
    require(payload["recipe"] == WINDOW_RECIPE, "RECIPE_MISMATCH")
    require(
        payload["text_sha"] == spec.text_sha
        and row.get("id") == matrix_point_id(spec.text_sha),
        "POINT_ID",
    )
    require(
        type(payload["token_count"]) is int
        and payload["token_count"] == spec.token_count,
        "WINDOW_ROSTER",
    )
    require(payload["matrix_sha"] == expected.matrix_sha, "MATRIX_DIGEST")
    generations = payload["generations"]
    require(
        isinstance(generations, list) and len(generations) <= MAX_GENERATIONS,
        "GENERATION_ROSTER",
    )
    require(
        len(set(map(checked_generation, generations))) == len(generations),
        "GENERATION_ROSTER",
    )
    require(generation in generations, "GENERATION_MISMATCH")


def verify_membership(rows, expected, generation):
    """Exact metadata roster comparison, not a claim of vector readback."""
    checked_generation(generation)
    require(
        all(key == identity.spec.text_sha for key, identity in expected.items()),
        "EXPECTED_ROSTER",
    )
    seen = set()
    for row in rows:
        require(
            isinstance(row, dict) and isinstance(row.get("payload"), dict),
            "POINT_SCHEMA",
        )
        key = checked_key(row["payload"].get("text_sha"))
        require(key in expected and key not in seen, "GENERATION_ROSTER")
        _check_payload(row, expected[key], generation)
        seen.add(key)
    require(seen == set(expected), "GENERATION_ROSTER")
    return len(seen)


def _check_matrix(row, expected, vector=None):
    matrix = row.get("vector")
    intervals = expected.spec.intervals
    require(isinstance(matrix, list) and len(matrix) == len(intervals), "WINDOW_ROSTER")
    digest = hashlib.sha256()
    scores: list[float] = []
    for window in matrix:
        values = canonical(window)
        digest.update(vector_blob(values))
        if vector is not None:
            scores.append(math.fsum(a * b for a, b in zip(vector, values, strict=True)))
    require(digest.hexdigest() == expected.matrix_sha, "MATRIX_DIGEST")
    return scores


def verify_matrix(row, expected, generation):
    """Verify full staged contents against trusted identity, without a query."""
    checked_generation(generation)
    _check_payload(row, expected, generation)
    _check_matrix(row, expected)


def verify_hit(row, expected, generation, query):
    """Verify one selected matrix and its singleton-query maximum."""
    checked_generation(generation)
    _check_payload(row, expected, generation)
    scores = _check_matrix(row, expected, canonical(query))
    best = max(range(len(scores)), key=scores.__getitem__)
    score = row.get("score")
    require(
        type(score) in (float, int)
        and math.isfinite(score)
        and abs(score - scores[best]) <= SCORE_TOLERANCE,
        "SCORE_MISMATCH",
    )
    start, end = expected.spec.intervals[best]
    return {
        "text_sha": expected.spec.text_sha,
        "score": scores[best],
        "winning_window": {"start": start, "end": end},
    }
