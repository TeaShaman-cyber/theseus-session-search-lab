"""One bounded cloud execution with durable metadata and fail-closed ownership."""

from pathlib import Path
import tempfile
import uuid

from .local_semantic import require
from .maxsim_cloud_refresh import stage_from_neon, validate_plan
from .maxsim_manifest import MAX_BYTES, _read
from . import maxsim_operator
from .maxsim_operator import _previous_expected
from .qdrant_index import checked_key
from .semantic_operator import _publish_immutable_record


def _restore(directory, name, doc):
    require(isinstance(doc, dict), "CLOUD_METADATA_MISSING")
    _publish_immutable_record(directory, directory / name, doc, _read, max_bytes=MAX_BYTES)


def run_job(store, generation, plan_sha, readers_factory, index_factory, encoder_factory,
            *, previous_generation=None, max_batches):
    """The store is the durable metadata boundary, not the source authority.

    Successful bounded invocations release their claim. An exception after
    acquisition deliberately retains the claim: remote writes may be pending.
    Only an operator may reconcile a terminated execution and clear its claim.
    """
    checked_key(generation)
    require(type(max_batches) is int and max_batches > 0, "STAGE_BATCH_LIMIT")
    doc = store.read(f"maxsim-plan-{generation}.json")
    plan, pins, _ = validate_plan(doc, plan_sha)
    require(doc["generation"] == generation, "CLOUD_PLAN_GENERATION")
    with tempfile.TemporaryDirectory(prefix="maxsim-job-") as tmp:
        root = Path(tmp)
        inputs = root / "inputs"
        receipts = root / "receipts"
        inputs.mkdir(mode=0o700)
        receipts.mkdir(mode=0o700)
        if previous_generation is not None:
            checked_key(previous_generation)
            for kind in ("encoded", "ready"):
                name = f"maxsim-{kind}-{previous_generation}.json"
                _restore(receipts, name, store.read(name))
            _previous_expected(receipts, previous_generation)
        readers = readers_factory(pins)
        token = uuid.uuid4().hex
        require(store.claim(generation, token) is True, "CLOUD_WRITER_BUSY")
        expected_names = {
            f"maxsim-stage-{generation}-{start}.json"
            for start in range(0, len(plan.keys), maxsim_operator.STAGE_BATCH_SIZE)
        }
        checkpoints = store.checkpoints(generation)
        require(isinstance(checkpoints, dict) and set(checkpoints) <= expected_names,
                "CLOUD_CHECKPOINT_ROSTER")
        for name, record in checkpoints.items():
            _restore(receipts, name, record)
        for kind in ("encoded", "ready"):
            name = f"maxsim-{kind}-{generation}.json"
            record = store.read(name)
            if record is not None:
                _restore(receipts, name, record)

        def persist(name, record):
            store.append(token, name, record)
            require(store.read(name) == record, "CLOUD_METADATA_READBACK")

        result = stage_from_neon(
            doc, plan_sha, readers, inputs, receipts, index_factory(), encoder_factory(),
            previous_generation=previous_generation, max_batches=max_batches,
            persist=persist,
        )
        require(store.release(token) is True, "CLOUD_WRITER_RELEASE")
        return result
