"""Count payloads without logging requests, responses, texts or credentials."""
import json
import os
import resource
import time
from collections import defaultdict, Counter
from pathlib import Path
from session_search import semantic_transport as transport
from session_search import maxsim_neon_metadata as metadata
from session_search.maxsim_cli import main

counts = defaultdict(Counter)
original_read = transport._read_json
original_request = transport._request_json

class CountResponse:
    def __init__(self, response, counter):
        self.response, self.counter = response, counter

    def __getattr__(self, name):
        value = getattr(self.response, name)
        if name not in ("read", "read1"):
            return value
        def read(*args, **kwargs):
            result = value(*args, **kwargs)
            self.counter["response_body_bytes"] += len(result)
            return result
        return read

def measured_read(response, code, timeout):
    return original_read(CountResponse(response, counts[code]), code, timeout)

def measured_request(opener, request, timeout, code):
    count = counts[code]
    count["requests"] += 1
    count["request_body_bytes"] += len(request.data or b"")
    start = time.monotonic()
    try:
        return original_request(opener, request, timeout, code)
    except Exception:
        count["failed_requests"] += 1
        raise
    finally:
        count["elapsed_seconds"] += time.monotonic() - start

def net():
    path = Path("/sys/class/net/eth0/statistics")
    return {key: int((path / key).read_text()) for key in ("rx_bytes", "tx_bytes")}

transport._read_json = measured_read
transport._request_json = measured_request
metadata._request_json = measured_request
before = net()
started = time.monotonic()
rc = 1
try:
    rc = main([
        "cloud-stage-neon",
        "--generation", os.environ["SESSION_SEARCH_TARGET_GENERATION"],
        "--plan-sha256", os.environ["SESSION_SEARCH_TARGET_PLAN_SHA"],
        "--reuse-generation", os.environ["SESSION_SEARCH_REUSE_GENERATION"],
        "--reuse-plan-sha256", os.environ["SESSION_SEARCH_REUSE_PLAN_SHA"],
        "--local-source-corpus", "/accepted-corpus",
        "--max-batches", "1",
    ])
finally:
    after = net()
    print(json.dumps({"meter": "SS540_PILOT", "exit": rc, "elapsed_s": round(time.monotonic()-started,3),
                      "network": {k: after[k]-before[k] for k in before},
                      "http": dict(counts), "peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},
                     sort_keys=True), flush=True)
raise SystemExit(rc)
