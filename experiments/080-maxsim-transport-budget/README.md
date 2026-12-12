# #540 — offline MaxSim transport budget experiment

Base: 33786155d2ac39ddf904cddcd62803df52e1c3a2 (exact previously accepted production source tree).
This branch contains experimental evidence only, not a production patch. No Neon, Qdrant, Azure or source-router request is made by the probes. The corpus and vectors are synthetic; the encoder is the existing deterministic test fake. The real canonical operator, matrix verification, checkpoint and manifest logic execute against the existing test fixtures.

From repository root, in the existing Python 3.11 QA environment:

    PYTHONPATH=.:tests python -m unittest test_maxsim_neon_job test_maxsim_index test_maxsim_cloud_refresh -q
    PYTHONPATH=.:tests python experiments/080-maxsim-transport-budget/probe.py
    PYTHONPATH=.:tests python experiments/080-maxsim-transport-budget/batch_probe.py

## Results

The 1,024-document experiment includes a 384-document prior READY generation and 256 previously staged positions (64 new). All three execution schedules produced exactly equal records and points, with 576 newly encoded documents and no READY promotion.

| Schedule | Invocations | Metadata body RX | Descriptor RX | Metadata body TX | Qdrant full point reads |
|---|---:|---:|---:|---:|---:|
| Ephemeral, 4x64 batches | 4 | 1521396 | 0 | 365113 | 2240 |
| Persistent mirror, 4x64 batches | 4 | 585234 | 13101 | 365113 | 2240 |
| Single invocation | 1 | 585234 | 0 | 365113 | 1472 |

The mirror is a test facade around MemoryLedger, not a deployed SQL descriptor API. It models exact compact authoritative descriptors, immutable private files, digest/length checks and fail-closed missing records. The actual operator still uses its existing temporary directory and claim protocol. It does not yet reduce local hydration cost. Metadata counts are logical canonical ASCII bytes and descriptor JSON bytes, not measured provider network/billing. Read/write envelopes, TLS, source text and retries are not counted. Qdrant counts are synthetic compact JSON body sizes, not real transport timing or storage.

Four mirror recovery checks reject corrupted cached records and missing remote checkpoints, retain ownership on ambiguous append and reject another writer, and repair an absent vector using the canonical verification path. The explicit test-only reconciliation of lost response is not a production claim-clearing procedure.

The independent batch probe uses 64 synthetic documents with 1/2/5 windows (32 new, 32 reused). Existing single-point stage: 258 calls, 464058 RX + 159005 TX logical JSON bytes; candidate: 8 calls, 448824 RX + 151010 TX. Both read 96 matrices and write 32. Exact points and memberships match. Candidate preserves full digest and membership readback; corrupted/missing prior matrix, lost write reply and missing readback fail. Retry in the fake store after explicit test reconciliation yields the same points. Batch probe is a demonstration of transport grouping only, not a full integration with the operator/checkpoint protocol or a qualification of actual Qdrant request sizes.

## Decision and limits

Prefer one-time hydration in an already authorized runtime, with bounded checkpointed work, over hundreds of short processes. Consider durable immutable metadata mirroring for restart-heavy execution only if it is needed. A continuous job does not require the experimental mirror simply to avoid repeated hydration. Grouping Qdrant operations can cut round trips substantially but does not eliminate required vector bytes. Do not remove digest checks or rely on untrusted payload-only verification. No change to source/recipe/collection/serving authority, no new credential or service.

Before any actual backfill: qualify realistic token/window distribution, model compute phase, source text bytes, current provider control-plane quotas, storage growth, actual request/response sizes and retry reserve. Keep the existing single-writer/fail-closed claim contract; no automatic recovery of ambiguous claims. A real resource budget and bounded acceptance are still missing. Results are not a production speedup or a quota guarantee.
