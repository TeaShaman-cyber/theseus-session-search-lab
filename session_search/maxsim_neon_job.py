"""One bounded cloud execution with durable metadata and fail-closed ownership."""

from pathlib import Path
import tempfile
import uuid

from .local_semantic import require
from .maxsim_cloud_refresh import local_plan_readers, stage_from_neon, validate_plan
from .maxsim_manifest import MAX_BYTES, _read, validate_manifest
from . import maxsim_operator
from .maxsim_operator import _previous_expected
from .qdrant_index import checked_key
from .semantic_operator import _publish_immutable_record


def _restore(directory, name, doc):
    require(isinstance(doc, dict), "CLOUD_METADATA_MISSING")
    _publish_immutable_record(directory, directory / name, doc, _read, max_bytes=MAX_BYTES)


def _partial_expected(store, directory, selector, target_plan):
    """Restore immutable checkpoints against their exact trusted older plan."""
    generation, digest = selector
    checked_key(generation)
    prior_doc = store.read(f"maxsim-plan-{generation}.json")
    plan, _, _ = validate_plan(prior_doc, digest)
    require(prior_doc["generation"] == generation
            and generation != maxsim_operator.generation_id(target_plan), "CLOUD_PLAN_GENERATION")
    checkpoints = store.checkpoints(generation)
    expected_names = {
        f"maxsim-stage-{generation}-{start}.json"
        for start in range(0, len(plan.keys), maxsim_operator.STAGE_BATCH_SIZE)
    }
    require(isinstance(checkpoints, dict) and set(checkpoints) <= expected_names,
            "CLOUD_CHECKPOINT_ROSTER")
    known = {}
    for start in range(0, len(plan.keys), maxsim_operator.STAGE_BATCH_SIZE):
        name = f"maxsim-stage-{generation}-{start}.json"
        if name not in checkpoints:
            break
        _restore(directory, name, checkpoints[name])
        batch = maxsim_operator._load_checkpoint(
            directory / name, generation, start, plan.keys[start:start + maxsim_operator.STAGE_BATCH_SIZE])
        known.update(batch)
    require(len(checkpoints) == (len(known) + maxsim_operator.STAGE_BATCH_SIZE - 1)
            // maxsim_operator.STAGE_BATCH_SIZE, "CLOUD_CHECKPOINT_ROSTER")
    return {key: known[key] for key in target_plan.keys if key in known}


def _complete_receipt(store, generation, plan, *, skip_staged):
    ready = store.read(f"maxsim-ready-{generation}.json")
    if ready is None and not skip_staged:
        return None
    manifest = store.read(f"maxsim-encoded-{generation}.json")
    if ready is None and manifest is None:
        return None
    expected = validate_manifest(plan, manifest)
    if ready is not None:
        require(ready == maxsim_operator._ready_record(manifest), "READY_RECEIPT_MISMATCH")
    return {"status": "READY_RECEIPT_PRESENT" if ready is not None else "ENCODED_RECEIPT_PRESENT",
            "generation": generation, "distinct": len(expected),
            "verification_level": "plan_metadata_only"}


def run_job(store, generation, plan_sha, readers_factory, index_factory, encoder_factory,
            *, previous_generation=None, max_batches, reuse_checkpoint=None, local_corpus=None,
            skip_ready=False, skip_staged=False):
    """The store is the durable metadata boundary, not the source authority.

    Successful bounded invocations release their claim. An exception after
    acquisition deliberately retains the claim: remote writes may be pending.
    Only an operator may reconcile a terminated execution and clear its claim.
    """
    checked_key(generation)
    require(type(max_batches) is int and max_batches > 0, "STAGE_BATCH_LIMIT")
    doc = store.read(f"maxsim-plan-{generation}.json")
    plan, pins, assigned = validate_plan(doc, plan_sha)
    require(doc["generation"] == generation, "CLOUD_PLAN_GENERATION")
    if skip_ready or skip_staged:
        completed = _complete_receipt(store, generation, plan, skip_staged=skip_staged)
        if completed is not None:
            return completed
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
        reuse = {}
        if reuse_checkpoint is not None:
            reuse = _partial_expected(store, receipts, reuse_checkpoint, plan)
            if previous_generation is not None:
                _, previous = _previous_expected(receipts, previous_generation)
                maxsim_operator._merge_known(previous, reuse)
        readers = (readers_factory(pins) if local_corpus is None else
                   local_plan_readers(plan, pins, assigned, local_corpus))
        token = uuid.uuid4().hex
        require(store.claim(generation, token) is True, "CLOUD_WRITER_BUSY")
        if skip_staged:
            # Close the race with a previous bounded worker completing and
            # releasing its claim between the preflight and our acquisition.
            completed = _complete_receipt(store, generation, plan, skip_staged=True)
            if completed is not None:
                require(store.release(token) is True, "CLOUD_WRITER_RELEASE")
                return completed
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
            persist=persist, reuse_expected=reuse,
        )
        require(store.release(token) is True, "CLOUD_WRITER_RELEASE")
        return result
