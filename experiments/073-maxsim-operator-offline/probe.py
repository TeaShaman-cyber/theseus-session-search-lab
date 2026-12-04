"""End-to-end operator smoke with real offline USER2 and an in-memory provider."""

import json
from pathlib import Path
import sys
import tempfile

import numpy as np
from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.corpus_store import ingest_artifact
from session_search.local_user2 import User2Encoder
from session_search.maxsim_index import MaxSimIndex
from session_search.maxsim_operator import refresh, search
from session_search.semantic_generation import capture_generation
from test_corpus_store import _message, _write_capture
from test_maxsim_index import FakeMaxSim


def run(model):
    encoder = User2Encoder(model)
    long = " ".join(
        ["The team reviewed the report."] * 100
        + ["Preserve the archive."]
        + ["The meeting was scheduled."] * 100
    )
    texts = ["Проверка сохранения исходного сообщения.", long]
    query = "Which instruction says to preserve the archive?"
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        corpus, receipts = root / "corpus", root / "receipts"

        def ingest(name, messages):
            ingest_artifact(
                _write_capture(
                    root / (name + ".zip"),
                    name,
                    [_message(str(i), t, float(i + 1)) for i, t in enumerate(messages)],
                ),
                corpus,
            )

        ingest("first", texts + [texts[0]])
        prior = capture_generation(corpus)
        transport = FakeMaxSim()
        index = MaxSimIndex(
            transport,
            NoOpTracerProvider().get_tracer("test"),
            NoOpMeterProvider().get_meter("test"),
        )
        first = refresh(corpus, receipts, index, encoder)
        assert first["status"] == "READY" and first["encoded"] == 2
        replay = refresh(corpus, receipts, index, encoder)
        assert replay["encoded"] == 0 and replay["reused"] == 2
        assert not replay["receipt_created"]
        ingest("second", ["A separate note about the database."])
        delta = refresh(corpus, receipts, index, encoder, previous_plan=prior)
        assert delta["encoded"] == 1 and delta["reused"] == 2
        result = search(
            corpus, receipts, index, encoder, query, limit=3, max_bytes=65536
        )
        assert result["status"] == "FOUND" and len(result["groups"]) == 3
        assert result["feedback_required"] and len(result["request_ref"]) == 32
        assert sum(g["occurrence_count"] for g in result["groups"]) == 4
        q = np.asarray(encoder.encode([query], query=True)[0], dtype=np.float64)
        expected = {}
        for text in texts + ["A separate note about the database."]:
            rows = encoder.encode_windows([text])["documents"][0]
            scores = np.asarray([w["vector"] for w in rows], dtype=np.float64) @ q
            best = int(np.argmax(scores))
            expected[text] = (
                float(scores[best]),
                rows[best]["start"],
                rows[best]["end"],
            )
        assert [g["text"] for g in result["groups"]] == sorted(
            expected, key=lambda t: -expected[t][0]
        )
        errors = []
        for g in result["groups"]:
            score, start, end = expected[g["text"]]
            errors.append(abs(score - g["representative"]["score"]))
            assert g["winning_window"] == {"start": start, "end": end}
        assert max(errors) <= 1e-5
        windows = sum(len(p["vector"]) for p in transport.points.values())
    return {
        "status": "PASS",
        "scope": "synthetic local USER2 with in-memory Qdrant fake",
        "documents": 3,
        "windows": windows,
        "occurrences": 4,
        "initial_encoded": first["encoded"],
        "replay_encoded": replay["encoded"],
        "delta_encoded": delta["encoded"],
        "delta_reused": delta["reused"],
        "independent_rank_and_window_parity": True,
        "max_score_error": max(errors),
        "feedback_request_ref_present": True,
        "feedback_write_performed": False,
    }


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
