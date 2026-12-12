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

## Actual corpus size and local CPU qualification (read-only)

Canonical host capture of the retained private corpus matched the previously accepted all-provider plan: entire source receipt, generation and sorted keys; 113708 distinct texts, 216819 occurrences, 185695579 unique UTF-8 bytes, 13.641 s, peak RSS 433956 KiB. No new corpus export, no live database scan. This establishes exact equality with the previously qualified plan, not a fresh live catalog acceptance.

The real tokenizer scan and small encoder comparison ran inside the existing immutable USER2 image sha256:9540fb3627bb8a763479eea9c6c1da9fe753260d0896f0c5ad1abe8558faffa4, with no network, read-only corpus and plan mounts, read-only container filesystem, a bounded writable tmpfs, no cloud credentials. The probes check the complete canonical occurrence and key identity against the qualified private plan again; the host capture additionally verified ledger/projection consistency. Reproduction requires authorized local custody of that private corpus and plan; never commit them or the text/hash-level results. Set local paths in shell variables CORPUS, PLAN; run from repo root:

```sh
DIR=experiments/080-maxsim-transport-budget
# The existing accepted image is already present; do not download another model.
for script in window_probe.py encoder_probe.py; do
  docker run --rm --network none --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,size=128m,mode=1777 \
    --memory=2560m --memory-swap=2560m --cpus=1.5 --pids-limit=64 \
    --user "$(id -u):$(id -g)" -e USER=offline-probe \
    -e TORCHINDUCTOR_CACHE_DIR=/tmp/torchinductor -e PYTHONPATH=/app \
    -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
    -e TOKENIZERS_PARALLELISM=false -e PYTHONDONTWRITEBYTECODE=1 \
    --mount "type=bind,src=$CORPUS,dst=/corpus,readonly" \
    --mount "type=bind,src=$PLAN,dst=/qualified-plan.json,readonly" \
    --mount "type=bind,src=$PWD/$DIR/$script,dst=/probe.py,readonly" \
    --entrypoint python session-search-user2:job-d729250 /probe.py
done
# For reuse_budget.py use the final JSON object of window_probe.py,
# not the progress stream, and the exact previously accepted prior plan/receipts.
PYTHONPATH=. python "$DIR/reuse_budget.py" "$PLAN" "$PRIOR_PLAN" "$RECEIPTS" \
  "$DIR/window-result.json" --stopped-prefix 3136 --ready-count 44788
```

Window scan: 156704 windows, 36515080 body tokens, 38987880 actual model input tokens including overlap and prefix, 88298 one-window documents, max 170 windows. Raw float32 vector bytes 240697344; excludes payload, index, segment/WAL/replication overhead, other collections and transport. Elapsed 133.59 s, peak RSS 714552 KiB (2 GiB limit for actual scan). No model encoding performed by window scan.

Historical receipt union: exact prior READY manifest and matching READY receipt validated, intersection 44787; 173 contiguous prior-generation checkpoints validated (11072 positions); merged identities agree, 1593 additional, total 46380 known identities / 60275 windows. Before the new generation's stopped checkpoint prefix, 67328 documents / 96429 windows lack historical expected identities, 148114944 raw bytes. Using last independently verified stop receipt (#540 comment 7651723830: 3136 positions) and canonical contiguous roster prefix, 1452 overlap historical known and 1684 additional staged; 65644 documents remain without either recorded identity. This is receipt arithmetic, not fresh verification that remote vectors still exist or that the current live target remains unchanged. Missing/corrupt historical matrix recovery may require more work.

Real encoder comparison: deterministic 32 midpoint strata of UTF-8 byte length, 44 windows, 10431 input tokens. After warmup, current per-document window stream 6.9151 s vs across-document groups of 8 via existing encode_windows 8.3036 s; model load 5.0274 s. 17/32 exact matrix digests differ, 17/44 vector digests differ; max component absolute difference 8.940696716308594e-08. This cross-document batching variant is rejected as a compatible optimization (slower here and violates exact matrix identity), not an assessment of retrieval-quality tolerance. No claim that sample is an unbiased runtime estimate; long-tail documents, warmup/cache behavior and different hardware matter. CPU model fell back to noncompiled mode as previously observed. Initial probe environment failures (script module path, read-only tempdir and unmapped uid in torch cache) were corrected without changing the model or source data; successful measurements use actual pinned model. No live vector data read or written.

Control-plane observations from prior read-only step: metadata Neon project Free, 379635757 public-transfer-counter bytes Dec 1-Jan 1; provider counter is not independently reconciled billing headroom. Qdrant cluster disk ~193 MB of 4 GiB, RAM ~155 MB of 1 GiB at observation; not a storage forecast. Guest 14 GB free disk, ~2.8 GiB available memory. Do not equate raw vector bytes with total storage, or project usage counters with confirmed current plan-wide quota. Actual remaining provider quotas, live storage amplification, final full verification JSON bytes and model throughput on any alternative runtime are not yet qualified. No resume.
