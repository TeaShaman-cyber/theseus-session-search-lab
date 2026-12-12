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

## Wire and CPU qualification; one-pass budget

The wire probe uses the same previously qualified private source mounts and
offline USER2 image as the window probe above, replacing the probe script
with wire_probe.py. Run with CPU caps 1.5 and 2, 2.5 GiB memory, two threads
as the canonical baseline; the script also compares one thread and repeats
two threads. No vectors, source text or per-document identities are emitted.
64 midpoint length strata, 94 windows, 24325 input tokens: actual canonical
float32 bytes 144384, client PUT JSON 784695, response-shaped JSON 784721,
gzip PUT 345380, gzip float32 134599. Exact JSON/binary reconstruction
verified. Compression is local only; no provider compression or gRPC
compatibility is claimed. 1.5 CPU two-thread runs 18.33/18.22 s; 2 CPU
10.57/12.68 s. One-thread variant changes 1/64 digests under both caps;
two-thread repeats have no mismatches within each container. Cross-container
digest parity was not independently measured; identical serialized sizes
are not proof. Samples are not full-job ETA guarantees.

Real isolated Qdrant 1.20.2 probe (local image
sha256:d277592721d2e3b73f9b797b53cf05e6a5bb2134f6d13fdbda4ca51782afbcac),
64 synthetic points, 32 reused/32 new, 1/2/5 windows. Actual REST payloads:
single 258 calls, 0.2757 s, 718454 request +1317533 response bytes; batch
8 calls, 0.0770 s, 710459 request +1245883 response bytes. Same final points
and exact digest/membership checks. Both 96 vector reads and 32 writes.
Independent readback outside timing passes. Additional 256-window batch
(170+86) succeeds with actual PUT request total 2059597 bytes and largest
response 1202629 bytes, both under existing 4 MB ceilings. Test-only
loopback HTTP adapter uses canonical serializer and strict bounded parsing;
no live TLS/auth qualification, cloud latency or production batch integration
claimed. Reproduce in a disposable network-none Qdrant container with
tmpfs storage, no published ports, 0.5 CPU /768 MiB; run Python client in
same isolated network namespace using existing USER2 image, repo experiment
and tests mounted read-only, PYTHONPATH=/app:/research:/tests. Remove the
exact test container at completion. Actual container removal verified.

Budget: reproduce with budget_probe.py using same private target/prior
plans, receipt directory and window-result.json/wire-2cpu.json, specifying
the previous observed stop prefix 3136 and prior READY count 44788.
Result JSON independently reproduced. One uninterrupted invocation restores
21089158 canonical bytes of fixed metadata plus <=575682 current
checkpoints, new checkpoints <=20300506 and final roster <=20468464:
<=62433810 logical read bytes and <=40768970 logical write bytes. The
bounds use the measured maximum token-count digit width; not HTTP or billing
bytes, exclude envelopes, concurrent use and retries. Known remaining
windows 58398, missing new identities <=94745 windows /65644 docs. For
Qdrant planning, 8349 bytes/window from client sample (not a universal
maximum), includes independent extra full verification: nominal
3895234299 B; conservative all-matrix-repair scenario 5233286784 B,
with 25% contingency 6541608480 B. Variable payload/control overhead and
unbounded retries are not covered by this estimate. No new transport
protocol needed for this estimate; budget actual wire bytes before scale.
Local source eliminates remote text retrieval if explicitly bound to exact
accepted snapshot. Neon current Free pricing states 5 GB public egress per
project/month (https://neon.com/pricing); actual metadata project counter
379635757 bytes, period Dec1-Jan1. Approximate available egress from that
counter 4.62 GB, not reconciled billing or storage/compute guarantee.
Qdrant disk/RAM limits separate from network transfer
(https://qdrant.tech/documentation/cloud/getting-started/).
No changes to live stores or writer, no new paid resources.

## Historical reconstruction counterexample

reconstruct_probe.py runs in the same pinned offline USER2 container with
the existing read-only corpus and target plan mounts, plus the previously
accepted prior plan at /prior-plan.json and private historical receipt
directory at /receipts (both read-only). It validates the saved READY and
partial checkpoint records, checks the complete captured source receipt and
roster, then selects 16 READY and 8 partial-only identities by deterministic
midpoint token-count strata. Both 1.5 and 2 CPU with the original two-thread
encoder reconstruct identically across these two containers (compared
ordered digest aggregate locally), but all 24 matrix digests differ from
historical receipts, despite exact matching DocumentSpec. The published
JSON contains counts and parity only, not text, vector data or identity
digests. 29 windows total. This is a counterexample to assuming historical
reconstruction parity from model/recipe identity alone, not evidence that
stored vectors are wrong. Cause (historical runtime, floating-point kernel
or another numerical detail) is not established. Continue exact reuse of
existing matrices; missing historical identities must fail closed rather
than overwrite or weaken digest verification. No corpus-wide reconstruction
or live vector read performed. No universal cross-hardware parity claim.

## First measured live pilot after acceptance of #541/#542

Accepted main 1dd5f923c825ceadb36a4c1ef02d11134f4697b9, identical tree
to reviewed #542 head ed750b1. One invocation on the existing exe.dev VM,
existing USER2 image sha256:9540fb3627bb8a763479eea9c6c1da9fe753260d0896f0c5ad1abe8558faffa4,
2 CPU / 2560 MiB, max-batches=1. Read-only accepted code mount;
private accepted corpus explicitly mounted for local capture (writable
directory required for the corpus mutation lock, no source modification
requested). Existing authorized metadata worker and collection binding,
checked against previously accepted target and prior plans. No Router
source credential, external model inference, new deployment or resource.
No change to the original stopped controller.

live_pilot_meter.py is an observation-only wrapper around the canonical
CLI and existing bounded HTTP reader, counting request/response body bytes,
calls, elapsed time and container network-interface deltas. It emits no
request headers, credentials, texts, point identities or vector contents.
For a future authorized invocation, use the same validated operator
selectors and scoped runtime bindings, mount the exact accepted code
and local corpus at /accepted-corpus, and invoke the meter as Python
entrypoint. This particular meter deliberately fixes max-batches to 1.
The successful experiment used the existing role and collection, not a
disposable substitute. Do not treat this script as a credential bootstrap
or an unattended full-backfill controller.

Observed 3136 -> 3200 staged positions, 30 new/34 reused, BUILDING.
Independent Neon readback: 50 checkpoints, 3200 positions, 113708 roster,
0 active writers. Container removed and verified absent. No READY or
serving promotion. 74.326 seconds total, peak RSS 1045772 KiB.
Neon 62 requests, 35545 request and 24511819 response body bytes,
44.2219 s; Qdrant 6 requests, 512748 request and 835964 response body
bytes, 0.7268 s. Interface RX 26234123, TX 972044 bytes.
HTTP measurements exclude headers/TLS; interface deltas include overhead
and incidental network traffic, not provider-billed quota. Most Neon
cost in this short run is one-time hydration; do not multiply this
per-invocation total by the remaining checkpoint count. The historical
reconstruction mismatch remains a fail-closed condition if a prior
matrix is absent or conflicting; this selected batch passed exact reuse
verification. One live batch does not establish a guaranteed full ETA,
all-matrix availability, storage amplification or billed headroom.
No unattended restart or serving activation.

## Eight-checkpoint live comparison

Same accepted main, image, two-thread encoder, scoped metadata worker and
collection binding, local accepted snapshot, 2 CPU /2560 MiB. The existing
live_pilot_meter.py was copied to scratch with only the fixed max-batches
literal changed from 1 to 8. No other instrumentation or production
code change. Before run: 3200 staged, 50 checkpoints, no writer.
Result: 3712 staged, 58 checkpoints, 267 new/245 reused, exit 0 BUILDING,
independent Neon readback zero writers. Total 115.692 s, peak 1049052 KiB.
Neon 76 requests, 125286 TX +24624226 RX body bytes, 50.8098 s.
Qdrant 48 requests, 3170785 TX +5858371 RX body bytes, 1.7161 s.
Interface RX 31733227 + TX 3810260 B. Compared to the prior one-checkpoint
run: 8x positions, 5.14x observed throughput, 6.12x less interface bytes
per position, only 202148 extra Neon HTTP body bytes. Not a controlled
identical-text speed benchmark; workloads differ. Do not extrapolate
repeated hydration to all remaining batches. No source-text network
retrieval. Measured provider counters may lag (Neon 379636897 B before
and immediately after; Qdrant disk 193343488 B before/after). These are
not proof of zero billed use. Existing compute and storage budgets and
fail-closed historical-identity verification remain applicable; 109996
positions remain. No serving promotion or unattended full run.

## Bounded continuous operational invocation

The accepted main and pinned USER2 runtime are unchanged. The separate
continuous_job_meter.py extends the observed live meter with a fixed maximum
of 1719 remaining 64-document checkpoints (from 3712/113708), per-service
HTTP body ceilings of 200 MiB metadata and 7 GiB vectors, and an 8 GiB
container-interface ceiling. These are engineering stop thresholds, not
provider quota/billing guarantees. A response can cross a threshold before
the guard sees received bytes; the operator stops fail closed, without
automatic claim clearing or retry. Existing strict response and request
limits remain active. Each emitted checkpoint event follows the original
persist callback's durable append and exact readback. The wrapper does not
modify source, recipe, matrices, checkpoint contents, or serving authority.
The operator is invoked once, not as a restart loop. The host launcher uses
the established scoped worker/collection binding, 2 CPU, 2560 MiB memory,
and a six-hour termination ceiling (not a duration prediction).
Run-specific status remains separate from this code; no completion or READY
claim follows from launching it. Four focused offline guard/observer tests
were red before implementation and green afterward.

## Interrupted previous-generation tail, not a corrupted committed matrix

Actual first failed current checkpoint at zero-based start 23872: 22 exact
historical matrices, 41 absent new points, one conflicting existing
uncheckpointed point at 23929. Its stored vector and payload digest verify;
only member is previous_partial, old plan position 11076 beyond immutable
prefix 11072. Fresh canonical two-thread encoder gives 358/384 different
float32 components, max abs delta 6.7055e-8, L2 delta 4.7642e-7, cosine
0.9999999999998884. This is numerical non-reproducibility, not evidence of
storage corruption. Previous partial tail [11072,11136): 56 known exact,
3 absent, 5 conflicting old-only uncommitted points. All five are absent
from all durable checkpoint/encoded identity records in independent Neon
SQL. Exact aggregate of canonical SHA256 bodies of the local historical
READY and previous plan/checkpoint records matches live Neon (2 and 174
records respectively). Current writer retained from the terminated run;
no running local container/session or Azure Job execution observed.

orphan_recovery.py is deliberately separate from canonical staging. It
requires independent owner proof of the committed set and exclusive
custody, verifies exact abandoned-only membership and original matrix
self-integrity, validates newly computed complete matrix identities,
durably archives the old rows before any replacement, rereads to reject
change, writes only the selected proven uncommitted points, and verifies
complete readback. Never use to recover a missing/conflicting committed
matrix or to weaken exact verification. Five isolated tests cover valid
replacement, committed identity, other membership, corrupt old bytes and
archive failure. No production code change; no READY/serving promotion.
The probes were actual read-only runs; first diagnostic attempt failed
because the container user cache environment was incomplete, corrected
with existing USER/TORCHINDUCTOR_CACHE_DIR settings. No private hashes,
texts, vectors or credentials are included in Git.

## Exact five-point recovery and resume

The operator preserved the exact original five self-valid old-only matrices
and their newly computed replacements in one private mode-0600 81763-byte
archive, fsync plus exact readback, within the existing private state directory
ss540-orphan-recovery-20261212. The archive is not published. Recovery used
the exact accepted source plan, committed roster, and pinned image; all five
fresh identities were computed twice with exact equality. One bounded
replacement of exactly five points, each with target-only membership; no
committed matrix, checkpoint, prior READY or serving authority changed.
Separate read-only container verified 5/5 full replacement digests and
payloads. Azure execution list terminal; old local process absent and lock
available. Existing release_v1 called only for the exact terminated claim
acquired 2026-12-12 16:09:19.843737+00. The first millisecond-rounded
timestamp comparison matched no row; exact microsecond readback then
released true. Independent Neon state zero writers, 373 checkpoints,
23872 positions, roster 113708. No blanket writer clear or retry loop.

resumed run ss540-continuous-resume-20261212 uses the exact previous one-shot
launcher and meter, with only run directory and remaining max-batches=1404
changed. Same source tree/image, resource ceilings and 6-hour termination
bound. Container START observed 21:37:46 UTC. No new resource. This is
resume evidence, not completion or READY; future failures remain fail
closed. The diagnostic/recovery scripts are research/operation artifacts,
not production changes or automatic repair authority. Focused helper
tests 5/5 and Ruff PASS; full canonical CI not rerun for this isolated
operator action.
