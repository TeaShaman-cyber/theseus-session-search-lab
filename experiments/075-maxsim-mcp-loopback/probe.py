"""Real local USER2/operator + loopback HTTP + actual JS MCP and fake feedback DB."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from wsgiref.simple_server import make_server, WSGIRequestHandler

import numpy as np
from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider

from session_search.corpus_store import ingest_artifact
from session_search.local_user2 import User2Encoder
from session_search.maxsim_http import make_application
from session_search.maxsim_index import MaxSimIndex
from session_search.maxsim_operator import refresh
from test_corpus_store import _message, _write_capture
from test_maxsim_index import FakeMaxSim


class Quiet(WSGIRequestHandler):
    def log_message(self, *_):
        pass


QUERY = "Which instruction says to preserve the archive?"


def prepare_fixture(root):
    texts = [
        "Проверка сохранения исходного сообщения.",
        " ".join(
            ["The team reviewed the report."] * 100
            + ["Preserve the archive."]
            + ["The meeting was scheduled."] * 100
        ),
        "A separate note about the database.",
    ]
    corpus, receipts = root / "corpus", root / "receipts"
    messages = texts + [texts[0]]
    ingest_artifact(
        _write_capture(
            root / "synthetic.zip",
            "synthetic",
            [_message(str(i), t, float(i + 1)) for i, t in enumerate(messages)],
        ),
        corpus,
    )
    return corpus, receipts, texts


def audit_rank(encoder, texts, observed):
    q = np.asarray(encoder.encode([QUERY], query=True)[0], dtype=np.float64)
    expected = {}
    for text in texts:
        windows = encoder.encode_windows([text])["documents"][0]
        scores = np.asarray([w["vector"] for w in windows], dtype=np.float64) @ q
        best = int(np.argmax(scores))
        expected[text] = (
            float(scores[best]),
            windows[best]["start"],
            windows[best]["end"],
        )
    assert [g["text"] for g in observed] == sorted(
        expected, key=lambda t: -expected[t][0]
    )
    errors = []
    for g in observed:
        score, start, end = expected[g["text"]]
        errors.append(abs(score - g["representative"]["score"]))
        assert g["winning_window"] == {"start": start, "end": end}
    assert max(errors) <= 1e-5
    return errors


def run(model):
    encoder = User2Encoder(model)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        corpus, receipts, texts = prepare_fixture(root)
        transport = FakeMaxSim()
        index = MaxSimIndex(
            transport,
            NoOpTracerProvider().get_tracer("test"),
            NoOpMeterProvider().get_meter("test"),
        )
        assert refresh(corpus, receipts, index, encoder)["status"] == "READY"
        app = make_application(
            corpus,
            receipts,
            index,
            encoder,
            "synthetic-test-token-not-for-production",
            max_bytes=65536,
        )
        with make_server("127.0.0.1", 0, app, handler_class=Quiet) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                proc = subprocess.run(
                    [
                        str(Path.home() / ".local/bin/node"),
                        str(Path(__file__).with_suffix(".mjs")),
                        str(server.server_port),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=True,
                )
                result = json.loads(proc.stdout)
            finally:
                server.shutdown()
                thread.join()
        observed = result["search"]["groups"]
        assert sum(g["occurrence_count"] for g in observed) == 4
        errors = audit_rank(encoder, texts, observed)
        assert result["feedback_readback"] and result["exact_replay"]
    return {
        "status": "PASS",
        "scope": "local loopback synthetic USER2 and MCP; fake Qdrant/SQL",
        "documents": 3,
        "occurrences": 4,
        "requested_limit": 35,
        "configured_limit": 40,
        "rank_and_window_parity": True,
        "maximum_score_error": max(errors),
        "feedback_readback": True,
        "exact_replay": True,
        "live_feedback_write": False,
    }


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, indent=2))
