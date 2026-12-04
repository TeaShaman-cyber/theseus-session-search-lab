# Shared USER2 compute and telemetry (#412, #109)

Azure Container Apps is the intended primary compute backend. The existing
local CPU adapter is the numerical reference and alternative runtime. The
Azure synthetic Job pilot in #412 qualified the pinned USER2 recipe on seven
synthetic vectors, not a production service or private-corpus permission.
Neither SQLite nor Neon needs to own the model runtime. Existing lexical
search, accepted source membership and generation authority remain unchanged.

## Shared application boundary

`session_search.embedding_service.EmbeddingService` accepts a JSON-compatible
object with exactly `recipe` (the existing local semantic RECIPE), `kind`
(`document` or `query`) and `texts` (ordered list of nonblank strings).
Response: the exact recipe and ordered vectors. Each result must have 384
finite, normalized FP32 components; returned values are canonicalized to FP32. Invalid recipe, batch,
roster or vector is rejected. First boundary limits: 8 texts and 1 MiB UTF-8
per batch, provisional until real source length distribution and throughput
are measured. This is a callable application boundary, **not an HTTP server,
Azure endpoint, CLI client or Neon integration**. A future authenticated
transport must also bound the body before parsing, sanitize returned errors,
validate caller authority and preserve this contract. No public ingress or
private-corpus transfer is authorized by this code.

## Observability contract

Reuse #109 and the existing Grafana Cloud (Tempo, Mimir), not a parallel
Application Insights or Log Analytics stack. `EmbeddingTelemetry` uses the
native pinned Python OpenTelemetry SDK/OTLP HTTP exporter; optional runtime
dependencies are in `requirements-embedding-telemetry.txt` (included in dev QA,
not imported by ordinary lexical CLI). Set operator-owned
`OTEL_EXPORTER_OTLP_ENDPOINT` and protected `OTEL_EXPORTER_OTLP_HEADERS` using
the established deployment secret mechanism, not code, ARM arguments or Git.
Without an endpoint, export is disabled. `SESSION_SEARCH_ENVIRONMENT` and
`SESSION_SEARCH_SERVICE_VERSION` use the existing naming convention. Choose a
separate explicit environment for Azure integration canaries. Resource:
`service.name=session-search-embedding`, `service.version`,
`deployment.environment.name`, fixed backend (`azure`/`google-cloud`/`local`) and USER2 model.

Spans `session_search.embedding.load` and `session_search.embedding.encode`
record load/batch execution latency, outcome (`OK`/`ERROR`), bounded error
class (`none`, `validation`, `internal`), kind and text count. A valid W3C
`traceparent` joins the incoming trace; baggage/tracestate and other incoming
headers are not accepted. No raw text, query, vector, content hash, exception
message, URL, credentials or per-request metric labels. Manual spans only;
no automatic HTTP/body/exception capture. Metrics: operation counter
`session_search_embedding_operations`, duration histogram
`session_search_embedding_duration` (seconds), successful text counter
`session_search_embedding_texts`. Metric dimensions are finite operation,
kind, result status and error class; resource labels distinguish runtime and
version. Counters are process-local/cumulative; resets or missing samples
are not global throughput or zero errors. Explicit bounded flush at job end
is a local SDK lifecycle operation, not proof of backend delivery.

Existing Grafana dashboard filters remain untouched. Candidate TraceQL:
`{ resource.service.name = "session-search-embedding" && resource.deployment.environment.name = "azure-embedding-candidate" }`.
Inspect actual metric names/labels in Mimir before writing dashboard queries.
Use same trace ID for future CLI/Neon client dispatch and encoder span. Cache
hit/miss, backlog and accepted-generation coverage belong to the separate
#412 content-cache/refresh layer; Azure billed consumption belongs to the
provider control plane, not inferred from encoder latency alone. Add signals
when the underlying operations exist; no fabricated counters or SLA.

Acceptance: deterministic SDK tests, loopback OTLP protobuf readback (success,
failure, W3C linkage and no payload/secret leakage), real synthetic USER2 smoke.
Then qualify authenticated Azure execution + OTLP delivery and independently
read back the exact success and deliberate failure traces and metric series in
Grafana before live dashboard changes or corpus use. Dedicated ingest-only
credential and deployment secret enrollment must be verified; do not copy
operator OAuth or existing Neon secrets. The Azure pilot #033 had an ephemeral
log readback gap; its deployment and billing cleanup are tracked separately in
#412. No new infrastructure in this PR.

## Google Cloud fallback (planned, not enabled)

Owner requested Cloud Run as a second cloud executor of the identical recipe.
Existing governed Google CLI is live; Cloud Run API is not enabled. Qualify
with synthetic parity and independent OTLP readback before routing requests.
Use the same application boundary, no new corpus or model. Finite route:
Azure, qualified Google Cloud, qualified local or explicitly deferred work.
Never retry validation, authentication or policy errors through a different
provider; no speculative duplicate jobs. Unverified remaining budget fails
closed. Actual free grant consumption, regional rates and ancillary storage/
egress charges require provider readback. No auto-provisioning or billing
change. See #412 and https://cloud.google.com/run/pricing .

## HTTP boundary (candidate)

`EmbeddingApplication(execute, credential)` is a WSGI callable on the fixed
POST `/v1/embeddings` route. Operator-supplied high-entropy bearer credential,
no anonymous inference; JSON body length capped before parsing, duplicate
keys/nonfinite constants rejected, existing batch/UTF-8 budget enforced,
response recipe and vectors validated and canonicalized. Errors are fixed
codes, responses no-store. Only `traceparent` is passed to the encoder.
Credential must be injected through a dedicated deployment secret, not a
URL, Git, ARM arguments or logging. Use an authenticated TLS ingress and a
production WSGI runtime with request/connection/concurrency/time limits,
strict framing and disabled body/header logging. The reference WSGI server
is for loopback tests only. Model concurrency remains one worker until
qualified. The callable alone is not a deployed Azure endpoint or proof of
provider credential policy. Existing Grafana OAuth is not an ingest token.
Cloud invocation and live OTLP readback remain separate acceptance checks.

## MaxSim window transport (#500)

Keep the original authenticated `/v1/embeddings` surface, USER2 model and
telemetry. The existing head recipe still supports query/document batches.
An explicit `WINDOW_RECIPE` request with `kind=document` and exactly one
text returns `recipe`, `token_count` and the complete ordered `windows`
array (`start`, `end`, `vector`). It does not silently truncate or downgrade
to the legacy recipe. The server verifies the planned token roster and
consumes at most the expected windows plus one sentinel. The HTTP client
checks all intervals and canonical FP32 vectors; the operator independently
checks the token count with the hash-pinned tokenizer. Current single-document,
256-window and HTTP byte budgets are implementation bounds, not permanent
product limits. The whole response is materialized; this is not network
streaming or a hard RSS guarantee.

`RemoteUser2Encoder` has no model-weight load or local inference. Its tokenizer
folder contains only the four pinned configuration/tokenizer files; library
versions are verified. The CLI reuses `SESSION_SEARCH_EMBEDDING_MODE=http`,
`SESSION_SEARCH_EMBEDDING_URL`, `SESSION_SEARCH_EMBEDDING_TOKEN` and adds
`SESSION_SEARCH_TOKENIZER_DIR`. The existing local CLI behavior is retained
for offline reference; explicit HTTP mode never falls back to local compute.
The real target is the already selected Azure Container Apps environment and
existing Qdrant Cloud, not a local Qdrant container or VM ingress. Preserve
the credential-bearing manual Azure Job and existing Grafana integration.
The Job's synthetic acceptance is not a deployed query HTTP endpoint.

Experiment077 verifies the extended protocol with the real pinned encoder
on loopback, a separate tokenizer-only client, actual existing Qdrant Cloud,
and a tiny synthetic accepted corpus. Exact score/rank/window parity,
source occurrences, zero re-encoding on replay and collection inventory
restoration are observed. Azure HTTP deployment, Neon generation-bound source
readback and agent activation remain separate; no private cloud transfer.
