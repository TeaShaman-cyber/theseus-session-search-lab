"""Offline SS540 transport experiment; real operator, synthetic ledger/index."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
from collections import Counter

from session_search.maxsim_neon_job import run_job
from session_search.maxsim_neon_metadata import canonical_body
from session_search.maxsim_cloud_refresh import prepare_plan_from_corpus
from session_search.maxsim_operator import refresh
from session_search.maxsim_manifest import _read
from session_search.semantic_operator import _publish_immutable_record
from session_search.shard_bundle import build_bundle
from session_search.maxsim_index import MaxSimIndex
from session_search.maxsim_matrix import matrix_point_id
from session_search.local_semantic import require
from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider
from test_maxsim_neon_job import MemoryLedger
from test_maxsim_cloud_refresh import CloudRefreshTest, Reader
from test_maxsim_operator import Encoder
from test_maxsim_index import FakeMaxSim


def size(x):
    return len(json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii"))


def digest(doc):
    return hashlib.sha256(canonical_body(doc).encode("ascii")).hexdigest()


class MeteredLedger(MemoryLedger):
    def __init__(self, records):
        super().__init__()
        self.records = copy.deepcopy(records)
        self.count = Counter()

    def read(self, name):
        doc = super().read(name)
        self.count["read_calls"] += 1
        self.count["body_rx"] += len(canonical_body(doc)) if doc is not None else 0
        return copy.deepcopy(doc)

    def checkpoints(self, generation):
        rows = super().checkpoints(generation)
        self.count["checkpoint_lists"] += 1
        self.count["body_rx"] += sum(len(canonical_body(x)) for x in rows.values())
        return copy.deepcopy(rows)

    def append(self, token, name, doc):
        self.count["append_calls"] += 1
        self.count["body_tx"] += len(canonical_body(doc))
        super().append(token, name, copy.deepcopy(doc))

    def descriptors(self, names):
        # Model a compact authoritative descriptor response, not an actual SQL API.
        rows = {name: {"digest": digest(self.records[name]), "size": len(canonical_body(self.records[name]))}
                for name in sorted(names) if name in self.records}
        self.count["descriptor_calls"] += 1
        self.count["descriptor_rx"] += size(rows)
        return rows

    def checkpoint_descriptors(self, generation):
        return self.descriptors(name for name in self.records if name.startswith(f"maxsim-stage-{generation}-"))


class Mirror:
    """Experimental facade only; same remote claim/append/release, no new authority."""
    def __init__(self, remote, directory):
        self.remote, self.directory = remote, directory

    def claim(self, generation, token):
        return self.remote.claim(generation, token)

    def release(self, token):
        return self.remote.release(token)

    def append(self, token, name, doc):
        self.remote.append(token, name, doc)

    def _checked(self, name, descriptor):
        path = self.directory / name
        if descriptor is None:
            require(not path.exists(), "MIRROR_REMOTE_MISSING")
            return None
        if path.exists():
            doc = _read(path)
        else:
            doc = self.remote.read(name)
            require(doc is not None, "MIRROR_REMOTE_MISSING")
        require(digest(doc) == descriptor["digest"] and len(canonical_body(doc)) == descriptor["size"],
                "MIRROR_DIGEST")
        if not path.exists():
            _publish_immutable_record(self.directory, path, doc, _read)
        return doc

    def read(self, name):
        return self._checked(name, self.remote.descriptors([name]).get(name))

    def checkpoints(self, generation):
        descriptors = self.remote.checkpoint_descriptors(generation)
        existing = {p.name for p in self.directory.glob(f"maxsim-stage-{generation}-*.json")}
        require(existing <= set(descriptors), "MIRROR_REMOTE_MISSING")
        return {name: self._checked(name, desc) for name, desc in descriptors.items()}


class MeteredIndex(FakeMaxSim):
    def __init__(self, points):
        super().__init__()
        self.points = copy.deepcopy(points)
        self.count = Counter()

    def __call__(self, method, path, body):
        result = super().__call__(method, path, body)
        self.count["calls"] += 1
        self.count["tx"] += size(body) if body is not None else 0
        self.count["rx"] += size(result)
        if path == "/points?consistency=all":
            self.count["vector_reads"] += len(result)
        if method == "PUT":
            self.count["vector_writes"] += len(body["points"])
        return result


def make_index(transport):
    return MaxSimIndex(transport, NoOpTracerProvider().get_tracer("test"),
                       NoOpMeterProvider().get_meter("test"))


def make_plan(f, name):
    bundle = f.inputs / (name + ".zip")
    manifest = build_bundle(f.corpus, provider="chatgpt", shard_id="chatgpt-0001", output_path=bundle)
    pin = {k: manifest[k] for k in ("shard_id", "provider", "generation_id", "source_manifest_sha256")}
    pin["state"] = "READY"
    return prepare_plan_from_corpus(f.corpus, [pin], {"chatgpt-0001": bundle}), pin


def run(store, doc, pin, texts, index, encoder, prev, partial=None, batches=4):
    return run_job(store, doc["generation"], doc["plan_sha256"],
                   lambda _: {pin["shard_id"]: Reader(pin, texts)},
                   lambda: index, lambda: encoder, previous_generation=prev,
                   reuse_checkpoint=partial, max_batches=batches)


def comparison():
    f = CloudRefreshTest()
    f.setUp()
    try:
        extra = [str(1000 + i) for i in range(381)]
        f.ingest("synthetic-prior", extra)
        texts = ["100", "200", "300", *extra]
        prior = refresh(f.corpus, f.receipts, f.index, Encoder(),
                        previous_generation=f.previous, provider="chatgpt")
        assert prior["distinct"] == 384 and prior["status"] == "READY"
        # Pick exact prior generation via canonical plan, not glob ordering.
        prior_plan, _ = make_plan(f, "synthetic-prior")
        prev = prior_plan["generation"]
        records = {f"maxsim-{k}-{prev}.json": _read(f.receipts / f"maxsim-{k}-{prev}.json")
                   for k in ("encoded", "ready")}
        old_texts = [str(2000 + i) for i in range(128)]
        f.ingest("synthetic-partial", old_texts)
        texts.extend(old_texts)
        old_plan, old_pin = make_plan(f, "synthetic-partial")
        old_gen = old_plan["generation"]
        records[f"maxsim-plan-{old_gen}.json"] = old_plan
        old_ledger = MeteredLedger(records)
        old_result = run(old_ledger, old_plan, old_pin, texts, f.index, Encoder(),
                         prev, batches=4)
        assert old_result["status"] == "BUILDING" and old_result["staged"] == 256
        extra_new = [str(3000 + i) for i in range(512)]
        f.ingest("synthetic-target", extra_new)
        texts.extend(extra_new)
        doc, pin = make_plan(f, "synthetic-target")
        records = copy.deepcopy(old_ledger.records)
        gen = doc["generation"]
        records[f"maxsim-plan-{gen}.json"] = doc
        partial = (old_gen, old_plan["plan_sha256"])
        expected_records = expected_points = expected_encoded = None
        stats = {}
        for label, budget, cached in (("ephemeral_4_batches", 4, False),
                                       ("single_invocation", 16, False),
                                       ("mirror_4_batches", 4, True)):
            remote = MeteredLedger(records)
            transport = MeteredIndex(f.transport.points)
            index = make_index(transport)
            encoder = Encoder()
            with tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp)
                invocations = 0
                while True:
                    store = Mirror(remote, directory) if cached else remote
                    result = run(store, doc, pin, texts, index, encoder, prev, partial, budget)
                    invocations += 1
                    assert remote.writer is None
                    assert invocations <= 16
                    if result["status"] == "STAGED_VERIFIED":
                        break
                    assert result["status"] == "BUILDING"
                assert result["distinct"] == result["staged"] == 1024
                assert f"maxsim-ready-{gen}.json" not in remote.records
                if expected_records is None:
                    expected_records = copy.deepcopy(remote.records)
                    expected_points = copy.deepcopy(transport.points)
                    expected_encoded = list(encoder.encoded)
                else:
                    assert remote.records == expected_records, "record parity"
                    assert transport.points == expected_points, "point parity"
                    assert encoder.encoded == expected_encoded, "encode parity"
                stats[label] = {"invocations": invocations, **dict(remote.count),
                                "qdrant": dict(transport.count),
                                "encoded": len(encoder.encoded),
                                "status": result["status"]}
        return {"docs": 1024, "prior_ready": 384, "partial_staged": 256,
                "partial_new": old_result["encoded"], "stats": stats,
                "parity": "exact ledger records, matrices, membership, encoded text order"}
    finally:
        f.doCleanups()


def recovery_checks():
    from unittest.mock import patch
    from test_maxsim_neon_job import NeonJobTest
    checks = []
    for scenario in ("tampered_cache", "remote_missing", "lost_append_reply", "missing_matrix"):
        t = NeonJobTest()
        t.setUp()
        try:
            f = t.fixture
            remote = MeteredLedger(t.ledger.records)
            with tempfile.TemporaryDirectory() as tmp, patch(
                    "session_search.maxsim_operator.STAGE_BATCH_SIZE", 1):
                directory = Path(tmp)
                def stage(remote=remote, directory=directory, f=f):
                    return run(Mirror(remote, directory), f.doc,
                               f.readers["chatgpt-0001"].pin,
                               ["100", "200", "300"], f.index, Encoder(), f.previous, batches=1)
                if scenario == "lost_append_reply":
                    original = remote.append
                    def lost_reply(token, name, doc, original=original):
                        original(token, name, doc)
                        raise RuntimeError("SIMULATED_LOST_REPLY")
                    with patch.object(remote, "append", side_effect=lost_reply):
                        with t.assertRaisesRegex(RuntimeError, "SIMULATED_LOST_REPLY"):
                            stage()
                    assert remote.writer is not None
                    before = copy.deepcopy(f.transport.points)
                    with t.assertRaisesRegex(ValueError, "CLOUD_WRITER_BUSY"):
                        stage()
                    assert f.transport.points == before
                    assert len(remote.checkpoints(t.gen)) == 1
                    # Test-only explicit reconciliation after known terminal execution.
                    assert remote.release(remote.writer[1])
                    assert stage()["staged"] == 2
                    assert stage()["status"] == "STAGED_VERIFIED"
                    checks.append("lost append response: no second writer; explicit test reconciliation resumes")
                    continue
                assert stage()["staged"] == 1
                checkpoint = next(directory.glob(f"maxsim-stage-{t.gen}-*.json"))
                before = copy.deepcopy(f.transport.points)
                if scenario == "tampered_cache":
                    doc = _read(checkpoint)
                    doc["rows"][0]["token_count"] += 1
                    checkpoint.write_text(json.dumps(doc))
                    with t.assertRaisesRegex(ValueError, "MIRROR_DIGEST"):
                        stage()
                    assert f.transport.points == before and remote.writer is not None
                    checks.append("tampered cached checkpoint: rejected, no index mutation")
                elif scenario == "remote_missing":
                    remote.records.pop(checkpoint.name)
                    with t.assertRaisesRegex(ValueError, "MIRROR_REMOTE_MISSING"):
                        stage()
                    assert f.transport.points == before and remote.writer is not None
                    checks.append("missing authoritative checkpoint: rejected, no index mutation")
                else:
                    row = _read(checkpoint)["rows"][0]
                    f.transport.points.pop(matrix_point_id(row["text_sha"]))
                    assert stage()["staged"] == 2
                    assert stage()["status"] == "STAGED_VERIFIED"
                    assert matrix_point_id(row["text_sha"]) in f.transport.points
                    assert remote.writer is None
                    checks.append("missing matrix: canonical repair on final verification")
        finally:
            t.doCleanups()
    return checks


if __name__ == "__main__":
    print(json.dumps({"comparison": comparison(), "recovery": recovery_checks()}, indent=2, sort_keys=True))
