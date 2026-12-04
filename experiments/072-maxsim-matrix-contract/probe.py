"""Offline actual USER2 matrix-contract smoke; no provider transport."""

import hashlib
import json
from pathlib import Path
import struct
import sys

import numpy as np

from session_search.local_user2 import User2Encoder
from session_search.maxsim_matrix import (
    DocumentSpec,
    build_point,
    verify_hit,
    verify_matrix,
    verify_membership,
)
from session_search.user2_windows import WINDOW_RECIPE


def run(model):
    encoder = User2Encoder(model)
    texts = [
        "Проверка сохранения исходного сообщения.",
        " ".join(
            ["The team reviewed the report."] * 100
            + ["Preserve the archive."]
            + ["The meeting was scheduled."] * 100
        ),
    ]
    points = []
    expected = {}
    for text in texts:
        spec = DocumentSpec.from_text(encoder.tokenizer, text)
        recipe, stream = encoder.encode_window_stream(text)
        assert recipe == WINDOW_RECIPE
        point, identity = build_point(spec, stream, "synthetic-g1", recipe=recipe)
        # Re-encode through the existing independent bounded response API.
        prior = encoder.encode_windows([text])["documents"][0]
        assert [(w["start"], w["end"]) for w in prior] == list(spec.intervals)
        assert (
            hashlib.sha256(
                b"".join(struct.pack("<384f", *w["vector"]) for w in prior)
            ).hexdigest()
            == identity.matrix_sha
        )
        verify_matrix(point, identity, "synthetic-g1")
        points.append(point)
        expected[spec.text_sha] = identity
    assert verify_membership(
        ({k: v for k, v in p.items() if k != "vector"} for p in points),
        expected,
        "synthetic-g1",
    ) == len(points)
    errors = []
    for query in (
        "Which instruction says to preserve the archive?",
        "Проверка сообщения",
    ):
        q = encoder.encode([query], query=True)[0]
        for point in points:
            key = point["payload"]["text_sha"]
            scores = np.asarray(point["vector"], dtype=np.float64) @ np.asarray(
                q, dtype=np.float64
            )
            best = int(np.argmax(scores))
            result = verify_hit(
                {**point, "score": float(scores[best])},
                expected[key],
                "synthetic-g1",
                q,
            )
            interval = expected[key].spec.intervals[best]
            assert result["winning_window"] == dict(
                zip(("start", "end"), interval, strict=True)
            )
            errors.append(abs(result["score"] - float(scores[best])))
    assert max(errors) <= 1e-5
    return {
        "status": "PASS",
        "scope": "offline synthetic actual pinned USER2, no backend",
        "documents": len(points),
        "windows": sum(len(p["vector"]) for p in points),
        "legacy_window_response_digest_parity": True,
        "matrix_readback": True,
        "metadata_roster_parity": True,
        "independent_scalar_score_checks": len(errors),
        "maximum_score_error": max(errors),
    }


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
