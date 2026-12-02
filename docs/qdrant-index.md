# Shared exact Qdrant candidate index (#412)

Owner accepted exact Qdrant search after experiments 034 and 035. This
adapter is a narrow, opt-in application boundary, not a deployed backend.
Existing BM25/SQLite, Neon and accepted source authority are unchanged.

## Invariants

- One collection per immutable USER2 recipe, 384 dimensions, `Dot` metric,
  keyword payload index on `generations`. Exact normalized FP32 vectors;
  Qdrant must not re-normalize bytes. Caller provisions and verifies this
  collection configuration independently. The adapter verifies single-replica
  replication/write consistency factors (both 1), 384d Dot FP32 and keyword
  index before each operation. Replicated collections are rejected. Reads
  explicitly use consistency=all and writes use wait=true, ordering=strong.
  No topology/config changes during an operation; no automatic provisioning.
- Point identity derives from the exact UTF-8 text SHA256 and recipe.
  Payload contains recipe, text digest, vector digest and generations only.
  No original text or conversation occurrence metadata is sent here.
  Digests and vectors are nevertheless private derived data. No permission
  to upload actual corpus data follows from this change.
- `fetch(keys)` returns existing canonical vectors (missing keys absent);
  caller encodes only missing content. `store(mapping)` never deliberately
  overwrites an existing vector; a byte conflict fails. Writes must return
  completed and independent readback must match. Batches max128 keys.
- `attach(keys,generation)` adds membership only; old memberships remain.
  Bounded 64 generation labels per point for this slice, no automatic GC.
  This is staging, not atomic generation publication. **Requires an
  externally serialized single writer**; fetch-then-upsert and payload
  merge are not distributed compare-and-swap. No published generation
  mutation is authorized. A failed or interrupted write can leave partial
  staging state; caller must reconcile before retry, then verify the entire
  membership roster/coverage before activation. Activation, deletion,
  concurrency control and retirement remain separate work under #412.
- `search(vector,generation,limit)` always requests exact=true, quantization.ignore=true and mandatory
  generation filter; validates point identity, recipe, membership, vector
  digest, FP32 shape/norm, score and returned order. Returns at most20
  content-key candidates, `UNADJUDICATED`. Does not prove result completeness
  or absence. Caller must resolve against the accepted source generation
  and verify occurrence eligibility; no evidence or source authority from
  vector payloads. Scope/session filtering and serving integration pending.

## Transport and observability

`QdrantIndex(transport,tracer,meter)` takes an operator-bound collection
transport `(method, relative_path, body) -> unwrapped Qdrant result`. Only
fixed operations are used. Transport must enforce endpoint/authentication,
TLS, finite response/request/time bounds and no redirects or blind retries.
It must reject unsuccessful HTTP or Qdrant status. No endpoint or secret
from agent input, no deployment credentials in Git. The adapter sanitizes
transport exceptions; unsuccessful readback is not a successful write.

Reuse existing OpenTelemetry providers from #109/#417. Client spans
`session_search.qdrant.fetch/store/attach/search` accept W3C parent context;
operation/status/provider metric labels only, duration in seconds and
operation counts. No text, hash, generation ID, vector, URL, credentials
or exception payload in spans or metrics. Local SDK acceptance is not
live Grafana delivery. Do not count SDK duration as Azure/Qdrant billing.

## Acceptance and next scope

Synthetic tests with real SDK and stateful fake transport cover content
reuse, immutable conflict, generation isolation, idempotent attachment,
invalid responses, incomplete writes and privacy-safe telemetry. Live
synthetic Qdrant smoke is separate from tests and production deployment.
Before real use: source-generation publication/coverage and readback,
portable durable vector copy, authenticated compute transport, scoped
retrieval and Grafana live acceptance. No automatic fallback or full
corpus upload. No Neon changes in this slice.

Provider references: https://qdrant.tech/documentation/scaling/consistency-guarantees/ and https://qdrant.tech/documentation/manage-data/quantization/ .

## Staging accepted text batches

`semantic_batch.stage_batch(index, execute, texts, generation)` connects the
existing embedding request/result contract to the Qdrant cache. Given up to
128 already accepted occurrences, it deduplicates exact UTF-8 content, reads
cached vectors first, sends only misses in batches of at most 8 texts and
1 MiB UTF-8, and persists each successfully verified batch. Membership is
attached after all vectors for this batch are available. An interrupted
encoding can leave reusable vectors without membership; replay reads these
before requesting new inference. All source authority, occurrence identity,
serialization, ambiguous-write reconciliation and generation readiness
remain caller-owned. `STAGED_BATCH` is not generation READY. Counts are per
batch (distinct/reused/encoded/occurrences), not global unique counts; the
caller may propagate a W3C traceparent across both backends. No production
transport or new external-data permission is implied.
