"""One bounded continuous invocation of the accepted operator; aggregate telemetry only."""
import json
import os
import resource
import time
from collections import defaultdict, Counter
from pathlib import Path

LIMITS = {"CLOUD_METADATA_HTTP": 200 * 1024**2, "QDRANT_HTTP": 7 * 1024**3}
INTERFACE_LIMIT = 8 * 1024**3
MAX_BATCHES = 1719


def admit(used, added, limit):
    if used + added > limit:
        raise RuntimeError("RESOURCE_BUDGET_LIMIT")


def checkpoint_observer(persist, observe):
    def wrapped(name, record):
        persist(name, record)
        observe(name, record)
    return wrapped


def run():
    from session_search import semantic_transport as transport
    from session_search import maxsim_neon_metadata as metadata
    from session_search import maxsim_neon_job as job
    from session_search.maxsim_cli import main

    counts = defaultdict(Counter)
    original_read = transport._read_json
    original_request = transport._request_json
    original_stage = job.stage_from_neon
    path = Path("/sys/class/net/eth0/statistics")

    def net():
        return {key: int((path / key).read_text()) for key in ("rx_bytes", "tx_bytes")}

    before = net()
    started = time.monotonic()

    def delta():
        return {key: value - before[key] for key, value in net().items()}

    def guard(code, added=0):
        c = counts[code]
        admit(c["response_body_bytes"] + c["request_body_bytes"], added, LIMITS[code])
        admit(sum(delta().values()), 0, INTERFACE_LIMIT)

    class CountResponse:
        def __init__(self, response, code):
            self.response, self.code = response, code

        def __getattr__(self, name):
            value = getattr(self.response, name)
            if name not in ("read", "read1"):
                return value

            def read(*args, **kwargs):
                result = value(*args, **kwargs)
                counts[self.code]["response_body_bytes"] += len(result)
                guard(self.code)
                return result
            return read

    def measured_read(response, code, timeout):
        return original_read(CountResponse(response, code), code, timeout)

    def measured_request(opener, request, timeout, code):
        count = counts[code]
        body_bytes = len(request.data or b"")
        guard(code, body_bytes)
        count["requests"] += 1
        count["request_body_bytes"] += body_bytes
        start = time.monotonic()
        try:
            return original_request(opener, request, timeout, code)
        except Exception:
            count["failed_requests"] += 1
            raise
        finally:
            count["elapsed_seconds"] += time.monotonic() - start

    def emit(event, **fields):
        print(json.dumps({"event": event, "elapsed_s": round(time.monotonic()-started, 3),
                          "network": delta(), "http": dict(counts),
                          "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                          **fields}, sort_keys=True), flush=True)

    def observe(name, record):
        if name.startswith("maxsim-stage-"):
            emit("CHECKPOINT_VERIFIED", staged=record["start"]+len(record["rows"]))

    def stage(*args, **kwargs):
        kwargs["persist"] = checkpoint_observer(kwargs["persist"], observe)
        return original_stage(*args, **kwargs)

    transport._read_json = measured_read
    transport._request_json = measured_request
    metadata._request_json = measured_request
    job.stage_from_neon = stage
    rc = 1
    try:
        emit("START", max_batches=MAX_BATCHES, body_limits=LIMITS, interface_limit=INTERFACE_LIMIT)
        rc = main([
            "cloud-stage-neon",
            "--generation", os.environ["SESSION_SEARCH_TARGET_GENERATION"],
            "--plan-sha256", os.environ["SESSION_SEARCH_TARGET_PLAN_SHA"],
            "--reuse-generation", os.environ["SESSION_SEARCH_REUSE_GENERATION"],
            "--reuse-plan-sha256", os.environ["SESSION_SEARCH_REUSE_PLAN_SHA"],
            "--local-source-corpus", "/accepted-corpus",
            "--max-batches", str(MAX_BATCHES),
        ])
    finally:
        emit("FINISH", exit=rc)
    return rc


if __name__ == "__main__":
    raise SystemExit(run())
