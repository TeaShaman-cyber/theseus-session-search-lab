# Federated serving promotion runbook

## Purpose

This is the canonical operator path for a data-only Session Search refresh:
new accepted corpus evidence should become live through the existing federated
Neon router and the existing App-backed Session Search identity.

The simple model is:

    accepted source evidence
      -> deterministic shard bundle
      -> fresh green Neon DATA project
      -> BUILDING -> READY generation
      -> existing reviewed shard FUNCTION host
           -> only its least-privilege database binding changes
      -> isolated router candidate
      -> existing production router identity / URI
      -> existing Arcade worker + tool refresh
      -> existing ChatGPT App

Keep those layers separate. A green data project is not automatically a
Function host, and a successful Neon control-plane deployment is not host
acceptance.

This runbook does not authorize a router/shard code release, auth rotation,
new provider topology, new App/server/tool identity, source-authority move, or
rollback deletion. Those are separate changes with their own Issue and
acceptance.

## Why this runbook exists

Issue #304 promoted the 2026-11-21 ChatGPT refresh successfully, but it exposed
three recurring sources of operator error:

1. Data and serving were conflated. The deterministic bundle/materializer path
   was correct, but documentation made it too easy to assume that each fresh
   green data project also had to receive a fresh copy of shard Function code
   and auth.
2. Environment update was mistaken for runtime reload. A Neon Function
   deployment can report completed/active while a long-lived module keeps a
   previously parsed module-scope catalog. The production router required a
   fresh runtime deployment before the new catalog bounds were actually served.
3. Control-plane success was mistaken for App freshness. Arcade worker tool
   discovery also needed an explicit refresh before the App-backed host exposed
   the new coverage state.

The resulting rule is deliberately boring:

    data verify
      -> BUILDING
      -> READY
      -> candidate serving endpoints
      -> candidate router acceptance
      -> production config update
      -> runtime redeploy
      -> Arcade refresh
      -> App-backed readback

Do not skip layers or infer one layer from another.

## Layer ownership

### Source / data authority

Accepted artifacts, ledger state, accepted-set identity, source manifest, and
provider export watermark are authority. Neon is a rebuildable projection.
Use the [corpus recovery handoff](corpus-recovery-handoff.md) to verify and
restore the accepted source before preparing shard bundles.

For provider-aware replacement shards, use the existing bounded source gate and
bundle contract:

- scripts/verify_shard_source.py;
- scripts/shard_bundle.py;
- [shard bundle transport](shard-bundle-transport.md).

A bundle is private transport data, not public repository content.

### Green data projects

Separate-project blue/green on the Neon Free plan refers to data projects. A
replacement generation belongs in a fresh target project so a near-full
production project is not asked to hold a second full generation.

Before dispatching a fresh target's first materializer workflow:

- Create the issue-owned DATA project in the existing dedicated Theseus Session
  Search organization using the governed organization-scoped Neon API. Keep
  the existing Arcade organization key (#107); do not introduce a per-shard
  key or interactive authorization step.
- Read the [credential boundary](federated-serving-plane.md#credential-boundary)
  **before** creating any SQL login. API-created roles inherit
  `neon_superuser` and are not suitable for this purpose. Apply the exact
  reviewed corpus migrations `sql/neon/001..009`, `011..013` and `015..016` to the empty
  target in order; skip optional feedback-only `010` (see
  [feedback storage boundary](feedback-sync.md#stores-and-failure-boundary));
  use the existing owner role for owner-owned DDL. Create fixed LOGIN roles
  through PostgreSQL, not the Management API. Give loader, READY marker and
  activator only their respective SET-only capability memberships
  (`INHERIT FALSE, SET TRUE`); give `session_search_serving` the bounded
  reader capability. See [Arcade lifecycle](arcade-bundle-consumer.md).
- Independently verify the exact project/branch/database, migration and
  login/capability postconditions, connection-URI resolution and actual
  fixed-role access. The serving login must not have direct messages/sessions
  SELECT; the initial generation table must be empty and ACTIVE NULL.
  A missing fixed role is a bootstrap failure, not a reason to rotate API keys.

The normal data path is already source-controlled:

1. privately stage the exact deterministic bundle in Google Drive;
2. run .github/workflows/smoke-session-search-arcade-inspector.yml;
3. run .github/workflows/materialize-session-search-building.yml;
4. independently read back the exact BUILDING generation/count/provenance;
5. run .github/workflows/promote-session-search-ready.yml;
6. independently read back READY.

The workflows are backed by the fixed-role Arcade materializer scripts described
in [Arcade bundle consumer](arcade-bundle-consumer.md). Do not replace this with
model-visible bundle bytes, ad-hoc direct SQL loading, or the historical direct
database-URL materializer merely because an operator shell is available.

ACTIVE is a compatibility/rollback surface. The production router pins exact
catalog generation IDs and must not infer serving authority from ACTIVE alone.

### Shard Function hosts

For a data-only refresh, do not upload shard Function code again merely because
the data project is new.

The shard Function is a serving adapter. It needs:

- the already reviewed Function source/runtime;
- the existing shared SESSION_SEARCH_SHARD_AUTH_TOKEN;
- a least-privilege session_search_serving database URL for the selected data
  project.

The current safe pattern is to create a candidate serving branch from the
already accepted live shard Function host so Function source and secret-backed
environment are inherited, then change only SESSION_SEARCH_DATABASE_URL to the
new green data project.

This is an explicit separation between Function host and data project. Do not
infer hosting from a project name.

Current old-project Function hosting is transitional operational state, not a
recommendation to keep coupling future serving infrastructure to historical data
projects forever. A dedicated Function-host migration is a separate architecture
change; do not smuggle it into a routine corpus refresh.

If a candidate cannot inherit the reviewed Function/auth environment safely,
stop. Do not extract the shared bearer into chat, logs, Git, ad-hoc plaintext
files, or a new model-visible secret store just to make the refresh proceed.

## Preflight

Before any production mutation:

1. Re-read the covering Issue and exact accepted-source receipt.
2. Use a clean checkout at the exact intended Git head.
3. Run ./tools/dev/check for any source/doc change that will accompany the
   rollout.
4. Read back the current App-backed Session Search surface:
   - current ChatGPT generations;
   - current provider watermark/currentness;
   - current queried/unavailable shards.
5. Read back the production router identity/URI and current environment key
   names. Do not print secret values.
6. Record the current catalog/generation vector and old blue data/serving state
   as rollback.
7. Confirm the replacement generation IDs, session/message counts, source
   manifest, time bounds, and accepted-set identity from the verified green
   data projects.
8. Confirm DeepSeek/xAI or any other unchanged catalog members from current
   runtime evidence rather than a dated document.

9. Confirm all Session Search-owned Neon projects are in the dedicated
   Theseus Session Search organization. Use the existing organization-scoped
   exe.dev Neon integration; do not create a second persistent route for
   historical Function hosts. Transfer an outlying project with its original
   IDs and URIs under explicit maintainer authority before continuing.

A dated deployment number, resource name, or housekeeping inventory is evidence,
not the procedure.

## Bounded pre-cutover readiness receipt

Before opening live candidate/cutover gates, collapse deterministic repository
mechanics into one runtime job:

    tools/dev/serving-promotion-readiness \
      --manifest /private/path/promotion-readiness.json \
      --run-qa \
      --output /private/path/promotion-readiness-receipt.json

This command is deliberately **read-only** with respect to Session Search
providers. It does not call Neon, Arcade, Drive, GitHub mutation APIs, the App,
or the router. It:

- pins the exact Git HEAD / branch and requires a clean worktree;
- runs canonical ./tools/dev/check once when --run-qa is supplied;
- hashes the complete QA stdout/stderr instead of copying it into the receipt;
- validates target generation identity from source-manifest identity;
- validates READY state, aggregate counts, finite observed bounds, accepted-set
  consistency and provider watermark binding;
- preserves explicit previous generation IDs as rollback metadata;
- emits a compact terminal READY_FOR_RUNTIME_GATES or BLOCKED receipt plus
  the remaining independent runtime gates.

The input is a versioned public-safe metadata manifest. It must not contain
database URLs, bearer/token/secret fields, Authorization material, private Drive
IDs, raw transcript text or other credential-bearing values. Unknown or
secret-like fields fail closed.

READY_FOR_RUNTIME_GATES does **not** authorize or prove promotion. It means the
deterministic/local layer is ready for the independently observed candidate
shard, candidate router, same-URI runtime reload, Arcade refresh and App-backed
acceptance gates described below.

Keep the manifest/receipt outside the repository when it describes a private
operational refresh. The command's JSON receipt is intended to replace repeated
chat-mediated git-status / QA / receipt-parsing / generation-comparison
round-trips with one bounded execution result.

## Candidate shard acceptance

For each replacement shard serving endpoint:

1. create the candidate serving branch from the accepted live Function host;
2. keep inherited Function source and shard-auth environment unchanged;
3. bind only the least-privilege green database URL;
4. require GET /health -> 200;
5. require unauthenticated POST /search -> 401;
6. require an authenticated, generation-pinned positive control;
7. require an authenticated negative control;
8. verify returned shard/generation provenance exactly;
9. independently verify the pinned SQL reader from migration 013 exists,
   is owned by session_search_owner, is STABLE and SECURITY DEFINER,
   has no PUBLIC EXECUTE, and is executable by the existing serving role
   without granting direct messages SELECT;
10. require unauthenticated POST /session-read -> 401 and authenticated
    generation-pinned browse -> OK, with a bounded first page, continuation
    and identical replay of the same continuation position.

READY describes the data generation, not the supported operations of its
serving Function. A replacement or unchanged shard cannot pass runtime
acceptance on health and search alone (incident #365/#367).

Prefer an operator surface that can inject the existing bearer without exposing
it. If no such surface is available, a disposable issue-tracked sanitized probe
that inherits auth may be used only as a fallback. It must return metadata only,
must not expose credentials or transcript text, and must be removed/read back
before completion.

## Candidate router acceptance

Create the non-production router candidate from the current production router
branch so code, router auth, shard auth, telemetry, PostHog, and feedback
configuration are inherited.

Change only the candidate values needed for the refresh:

- SESSION_SEARCH_CATALOG;
- SESSION_SEARCH_SOURCE_WATERMARKS;
- SESSION_SEARCH_SOURCE_SNAPSHOTS;
- a non-secret candidate environment/service label when useful.

Every catalog entry must include the exact READY generation and the verified
finite time_min / time_max used by coverage. Omitting bounds degrades
session_coverage to UNKNOWN_COVERAGE even when search itself works.

Candidate acceptance requires:

- positive strict control -> FOUND;
- negative strict control -> NO_SIGNAL;
- exact expected generation provenance;
- all intended shards queried;
- unavailable_shards=[];
- both provider-scoped and broad fan-out where relevant;
- a browse capability matrix for **every** catalog shard, including unchanged
  ones: independent existing-session witness, exact generation, first page,
  continuation and replay all verified; any missing or failed row blocks
  production promotion. Use a witness known to have a continuation.

Do not add a version-suffixed sibling Session Search tool to the production
gateway for this test.

## Production cutover

A routine data-only cutover preserves:

- production router project/branch/Function identity;
- production router URI;
- Arcade worker ID theseus-session-search;
- App/plugin identity and OAuth binding;
- router/shard auth;
- telemetry, PostHog, and feedback environment;
- unchanged provider shard endpoints/generations.

The normal production mutation is only:

1. update the exact SESSION_SEARCH_CATALOG;
2. update the exact SESSION_SEARCH_SOURCE_WATERMARKS;
3. verify all non-catalog environment key names remain present.

### Mandatory runtime reload

Do not treat an env-only Function deployment marked completed/active as proof
that module-scope configuration was reloaded.

The router parses catalog/currentness configuration into module-scope runtime
state. After a catalog/watermark environment update, force a fresh runtime
deployment of the existing accepted Function bundle/runtime on the same
production URI.

For a data-only refresh this is a runtime reload, not a code upload.

After that reload, directly verify protected production coverage/search metadata
where possible. The expected catalog generation IDs and time bounds must be
visible before blaming Arcade or the App.

## Arcade refresh

Keep the canonical remote server identity theseus-session-search.

If the production URI did not change, do not PATCH it merely for ceremony.
Regardless, after a backend runtime/config refresh call the supported worker tool
refresh:

    POST /v1/workers/theseus-session-search/tools/refresh
    Content-Type: application/json
    {}

On the governed exe.dev VM, use the already installed
`~/.local/bin/arcade-proxy-python` and the canonical
`theseus.arcade_proxy.client()` helper (pinned arcadepy 1.8.0 at the
2026-12-05 checkpoint). The `arcade-api` integration holds the project
credential provider-side. Do not retrieve, duplicate, or persist it in
the guest. See [Cloud Shell provider adapter](https://github.com/TeaShaman-cyber/theseus-cloud-shell/blob/main/providers/exe-dev/README.md)
and [Research #112](https://github.com/TeaShaman-cyber/theseus-research/issues/112)
for the original accepted route.

First verify the existing worker with the SDK's
`client().workers.get("theseus-session-search")`. Inspect only the worker
identity, enabled state and expected URI, not secret-bearing headers.
The gateway read is organization/project scoped:
`GET /v1/orgs/{org_id}/projects/{project_id}/gateways/{gateway_id}`.
Discover the actual organization/project using the existing authenticated
management surface. The SDK's generic `get` with
`cast_to=httpx.Response` permits bounded JSON metadata inspection; do not
dump the entire worker or gateway configuration.

On 2026-12-05, raw Python urllib against the integration returned HTTP
403 with Cloudflare error 1010, repeating the documented historical
client incompatibility in Research #112. The existing pinned SDK read
the same worker and scoped gateway successfully; no credential change
was needed. Treat unrelated authorization refusals independently;
do not assume every 403 is this client incompatibility. The raw
urllib failure does not establish that the authorized SDK route is down.

For an accepted backend deployment, use the documented worker refresh
through the authenticated SDK (generic `post`, with the exact existing
worker path above). Re-read the same gateway allowlist and perform fresh
App discovery and execution. The December 5 checkpoint verified SDK
worker/gateway reads, not a new successful refresh: the preceding
production deploy was refused by the host and independent readback
showed no change. Do not refresh an unmodified old runtime as evidence
of activating new semantics, or retry a refused production operation by
changing transport.

The native Arcade CLI previously required its own login configuration;
the ChatGPT Arcade management MCP does not expose in-place worker
refresh. Those are different surfaces, not substitutes for the existing
governed SDK. Do not delete/re-add the server, create a replacement
production worker, or create a second production tool identity to
defeat cache state.

If a candidate URI was temporarily used on an authorized operator path, restore
the original production URI before terminal acceptance and read it back.

## Terminal App-backed acceptance

Control-plane state is not enough. Use a fresh App-backed discovery path.

Require current discovery of the intended Session Search tools, including:

- TheseusSessionSearch.session_search;
- TheseusSessionSearch.session_browse;
- TheseusSessionSearch.session_coverage;
- TheseusSessionSearch.session_feedback;
- TheseusSessionSearch.session_feedback_get.

Then verify the source-currentness contract appropriate to the scoped provider:

1. for a provider-reporting export such as the accepted ChatGPT source, a window ending at or before the accepted provider watermark must return status=OBSERVED, catalog_bounds_complete=true, expected generation IDs and finite bounds, and source_currentness=VERIFIED_TO_PROVIDER_REPORTED_WATERMARK; a later/open window must return STALE_AFTER_PROVIDER_REPORTED_WATERMARK;
2. for a bounded provider export snapshot that does not claim provider completeness, currently Gemini Apps Activity, a window ending at or before source_snapshot.observed_through must return VERIFIED_TO_BOUNDED_PROVIDER_EXPORT_SNAPSHOT with the expected source_scope/basis; a later/open window must return STALE_AFTER_BOUNDED_PROVIDER_EXPORT_SNAPSHOT;
3. if neither one coherent watermark nor one coherent snapshot binding is independently verified for every eligible shard, require fail-closed UNKNOWN_WITHOUT_SOURCE_WATERMARK rather than inventing freshness;
4. a bounded strict positive search:
   - terminal FOUND;
   - expected new generation provenance;
   - unavailable_shards=[];
5. a provider-scoped positive search where useful;
6. a bounded impossible strict control:
   - NO_SIGNAL;
   - unavailable_shards=[].

For each exact current catalog shard, require a fresh authenticated App
browse of a known existing session with a continuation, using a bounded
page (for example limit=1, max_chars=1). Verify OK, no unavailable shards,
exact shard/generation/session binding, successful next page, and identical
page data and cursor when replaying the continuation. Request references
must be distinct across invocations; compare the page payload without
request_ref. Verify one stale-generation BLOCKED control with zero dispatch.
Every OK/BLOCKED result must carry its own router request_ref. Read back
at least one successful browse and the BLOCKED control in Tempo by exact
reference and verify the deployed source version and result status; for
success require a correctly classified child dispatch. Allow a bounded
telemetry indexing retry, never treat missing evidence as PASS. Read back an
existing feedback receipt without creating a synthetic production record.
Missing evidence or a failed per-shard row blocks terminal acceptance.

The provider-reported watermark is the conservative source-freshness boundary,
not the current wall clock or the latest observed message timestamp. An
export may contain verified messages created after its request time. Preserve
both exact values: a window beyond the watermark stays stale even if it
intersects the observed indexed bounds. Do not advance the watermark to the
latest message or drop verified evidence to satisfy a readiness check.
The accepted-set binding and finite observed bounds remain mandatory; the
separate bounded provider snapshot contract is unchanged.

## Rollback

Keep the previous blue data projects/generations and previous serving branches
until terminal host acceptance and the covering Issue explicitly discharges the
rollback obligation.

Rollback is:

1. restore the previous catalog and watermark binding;
2. force the same production router runtime reload;
3. refresh the existing Arcade worker tools;
4. run fresh App-backed coverage/search acceptance.

Do not rebuild corpus data during emergency rollback unless the retained rollback
assets themselves are unavailable.

## Diagnostic readiness for shard serving

Use the actual data-project and Function-host identities separately (see
docs/neon-housekeeping.md). Under #386, on each newly accepted data database,
verify that `pg_stat_statements` is available and preloaded. If authorized,
install it idempotently as the existing database owner:

    CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

Read back the extension version and observe the serving-role query statistics
after a real bounded search. Do not reset counters or export statement text;
compare counter deltas within the same statistics-reset epoch. This is
operational evidence, not a dependency of the serving SQL contract. The
database's aggregated execution timings do not include Function startup,
network/client wait or result decoding, and cannot identify an individual
failed HTTP request.

The shard handler records native Neon log phases for the validated SQL client
call: `session_search_db_client_start`, `session_search_db_client_end`, or
`session_search_db_client_error`. Each has a local request reference and, when
valid W3C context was received, trace ID and incoming parent span ID. The
router supplies a separate validated internal dispatch-span-ID header so that
the native log and DB-client span can correlate to the exact router dispatch
even if platform ingress inserts a different W3C parent. Do not equate the
incoming parent with the router dispatch. Terminal events include elapsed
client-call milliseconds. No raw SQL, arguments, URLs,
credentials, session IDs, message content or raw error is included in these
phase records. Correlate with Neon invocation logs and the router dispatch in
Tempo; absence of a terminal event alone does not establish a PostgreSQL fault.

With the existing OTLP exporter enabled, `session_search.db_client` is a
child of the shard's search/browse server span. A completed span measures
client-side duration, not server-side SQL duration. A terminated invocation
may never export its unfinished spans. Preserve the native phase-log witness.
Use the existing stack-scoped ingest policy (#109) and secure credential
projection. Do not extract runtime secrets or replace auth/database bindings.
For each shard, verify the existing Function URI, active deployment, env key
names, authenticated search/browse parity, and a real matching Tempo trace
and Neon log receipt. A completed deployment or configured OTLP endpoint is
not proof of ingestion. Do not make telemetry export a new unbounded wait
on the retrieval path.

## Failure localization

Use the smallest failing boundary:

| Symptom | First boundary to inspect |
| --- | --- |
| bundle/workflow mismatch | accepted evidence, bundle verify, materializer receipt |
| BUILDING never becomes READY | READY workflow / fixed-role Neon lifecycle |
| shard health works but authenticated query fails | Function auth / DB serving binding |
| candidate router reports unavailable shard | exact endpoint/generation/auth for that shard |
| search works but browse is QUERY_FAILED | per-shard /session-read capability, migration 013 and serving EXECUTE |
| search works but coverage is UNKNOWN_COVERAGE | missing/invalid catalog time_min/time_max |
| Neon env deploy says completed but old catalog is served | Function runtime/module-scope cache; force runtime redeploy |
| direct production HTTP is correct but App is stale | Arcade worker tool refresh / host discovery |
| Arcade control plane is correct but host schema is old | fresh ChatGPT App discovery/reconnect before more mutation |

Do not skip directly from one symptom to a new provider, new worker identity, or
secret rotation.

## Forbidden normal-path shortcuts

For a routine data-only refresh, do not:

- send shard ZIP/bundle bytes through model-visible base64 or chat tool payloads;
- use direct raw SQL materialization in place of the Arcade bundle lifecycle;
- upload Function code when the reviewed Function source did not change;
- extract or rotate shared auth merely to make a green project self-contained;
- infer Function hosting from the green data-project identity;
- accept completed deployment status without runtime/host readback;
- replace the canonical Arcade worker/App identity to clear cache;
- delete old blue data/serving state before rollback disposition.

## Completion receipt

The covering Issue should record only public-safe evidence:

- exact Git source head;
- accepted-set/source-manifest identities and aggregate counts;
- new data generation IDs and aggregate time bounds;
- candidate fan-out acceptance and unavailable count;
- production router identity/URI preservation;
- runtime redeploy/readback;
- Arcade worker identity/refresh readback;
- App-backed coverage/currentness/search acceptance;
- per-shard browse capability matrix and bounded exact-ref Tempo acceptance;
- dedicated Neon organization membership and unchanged canonical URI;
- rollback assets retained;
- disposable probe cleanup.

Never publish corpus text, private Drive IDs, database URLs, bearer values, or
secret material.
