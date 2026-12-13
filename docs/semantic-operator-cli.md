# Qualified semantic generation operator CLI

This is the operator seam for the cross-generation reuse contract qualified
under #412. It does not replace lexical Session Search, does not make
embeddings source authority, and does not activate production serving.

The command has eight operations:

- capture: verify the current accepted projection and print only aggregate
  occurrence/distinct counts plus the existing verification/currentness level.
  It performs no Qdrant or embedding call.
- refresh: encode only missing exact texts, attach the current generation,
  require exact Qdrant membership readback plus an unchanged source recapture,
  then atomically publish one private immutable READY receipt.
- status: recapture the current projection, require its matching private READY
  receipt, and independently compare exact Qdrant membership. It does not call
  the embedding backend.
- search: explicit private discovery using the current verified READY
  generation, exact Qdrant candidates and original source occurrence readback.
  The query is read from stdin and encoded locally; no default route changes.
- search-batch: an explicit JSON array of 1–8 queries, sharing the same
  pre/post generation capture, exact membership check and refresh lock.
  Query encoding and exact ranking remain per query.
- search-start: explicit private strict continuation snapshot, one exact
  ranked candidate roster and its first bounded page.
- search-page: read a page from that snapshot without query encoding or Qdrant.
- search-close: explicitly remove that snapshot (including after logical expiry).

Capture, refresh and status stdout is aggregate-only. It contains no source text, session/message IDs,
generation hash, content/occurrence/accepted-set hashes, vectors, credential
values, endpoint URLs or local paths. Corpus-derived digests remain
correlation-sensitive private state inside the READY receipt.

## MaxSim expected identity manifest (pilot #500)

`maxsim_manifest` stores the complete ordered roster of expected document
matrix identities independently of the Qdrant payload. The manifest binds a
verified accepted source capture, distinct window-recipe generation, text
SHA256, complete token count and ordered FP32 matrix digest. It contains no
source bodies or vectors. The captured source receipt is provenance; its
head-vector recipe is not the MaxSim representation. Private digests remain
correlation-sensitive. The roster must come from trusted encoder output, not
from provider self-report. This module does not independently encode or verify
those expected vectors.

The manifest is **ENCODED_ROSTER**, not READY. It reuses the existing private
receipt directory and atomic no-clobber publication, locks and source
recapture. Exact replay is idempotent; conflicting or stale publication fails.
A complete roster is limited to 150000 documents and 32 MiB serialized bytes
(provisional pilot limits), with file budget checked before publication and
bounded strict-JSON readback. Reading against a supplied captured plan alone
does not assert live source currentness. The same-owner private directory is
the trust boundary, not a signature/authentication system.

The next operator slice must verify staged matrix bytes and exact membership,
then bind the manifest digest to a separate READY receipt. No new CLI command,
consumer route, deployment, or private-data transfer is introduced here.

## Native MaxSim index adapter (pilot #500)

`MaxSimIndex` reuses the bounded collection HTTP transport and aggregate
telemetry. It requires a separately configured 384-dimensional Dot/MaxSim
single-replica collection with the generations keyword index. The head-vector
adapter refuses multivector collections. `stage` admits one complete matrix
with a trusted expected identity; verifies any existing matrix before reuse,
never overwrites conflicting content, preserves old memberships, and verifies
full matrix bytes and memberships after a write. Reuse without a supplied
matrix requires the expected existing point to be present. The caller must
serialize writers and own the trusted identity source. No collection lifecycle.

`members` checks every paginated metadata record against the expected identity
roster. `search` uses exact singleton MaxSim and a metadata-only query, then
verifies each selected matrix and winning interval in batches of at most 256
expected windows and 128 points. Only aggregate candidate records are retained
between batches. This is a logical window bound, not a hard RSS or HTTP byte
claim; existing transport byte limits still apply. Search requires the full
expected result count and verifies backend score order and selected scores;
it does not independently compute the global rank or guarantee fresh cutoff
tie order. The caller owns source capture, locking and READY publication.

This adapter is tested against a deterministic fake collection, not yet live
qualified as an integrated operator. No default, consumer schema, or production
configuration changes.

## Source-bound MaxSim operator (pilot #500)

`maxsim_operator.refresh` uses the pinned encoder (local reference or explicit HTTP), accepted projection
capture, private receipt-directory lock, and exact expected matrix identities.
It stages each complete document, verifies existing bytes before reuse and
checks full generation membership. Under the source recheck lock it publishes
an immutable encoded manifest and a distinct READY receipt binding its digest.
An interruption before manifest publication may require re-encoding; matching
existing matrices are not overwritten. Missing derived matrices can be
reconstructed from the verified source only if their full identity matches
the saved manifest; conflicting bytes remain an error. Reuse across changed
generations accepts an explicitly selected saved private READY manifest;
no previous source text or in-memory plan is required. Historical metadata
validation checks its content roster, source generation and manifest digests,
not live historical source consistency. Each reused matrix still requires
complete byte verification.
The caller must serialize all writers using the same private directory and
collection; the receipt is not a provider authentication mechanism.

`search` requires both matching records and current exact membership, verifies
selected matrices, rechecks source identity and reads all admitted original
occurrences. Output retains existing group shape with `winning_window`,
including its bytes in the group output budget. Each successful invocation
has a fresh `request_ref` and `feedback_required: true`. These are local API
fields, not proof of actual feedback submission or telemetry correlation.
Source coverage is projection-relative; source watermark currentness remains
unknown. Experiment073 uses real pinned offline USER2 with an in-memory
provider and independent rank/window reference. No live backend or consumer
activation or mandatory feedback enforcement is introduced here.

## Explicit MaxSim CLI (pilot #500)

    python -m session_search.maxsim_cli refresh
    python -m session_search.maxsim_cli status
    python -m session_search.maxsim_cli search --limit 8

Set `SESSION_SEARCH_CORPUS`,
`SESSION_SEARCH_MAXSIM_RECEIPT_DIR`, and `SESSION_SEARCH_MAXSIM_COLLECTION_URL`
for the private operator. Optional `SESSION_SEARCH_MAXSIM_API_KEY` is injected
by the runtime. No fallback to the legacy collection or receipt directory.
For the cloud encoder use `SESSION_SEARCH_EMBEDDING_MODE=http`, the existing
embedding endpoint/token configuration and `SESSION_SEARCH_TOKENIZER_DIR`.
For offline reference use `SESSION_SEARCH_EMBEDDING_MODE=local` and
`SESSION_SEARCH_LOCAL_MODEL` (legacy local default retained). HTTP failure
never triggers local model loading. See `docs/embedding-backend.md`.
For incremental refresh after restart, privately select the prior generation
from the saved `maxsim-ready-<generation>.json` filename and set
`SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION`; unset it for ordinary refresh.
No automatic selection by filename order or modification time. The same-owner
private receipt directory is the trust boundary. Historical READY metadata is
checked before reuse and matrix bytes checked against its expected identity.
A previously interrupted first build may still need re-encoding.

Status is aggregate-only, verifies current source and metadata membership,
requires no model, and does not reread every matrix. Search takes the query
from bounded stdin, emits private source evidence, and requires authorized
access to the source and collection. Successful results carry a request_ref
for feedback; no feedback delivery or live consumer route is implied.

## MCP integration candidate (#500)

The existing `session_search` identity can advertise `semantic` only if an
explicit semantic callback and feedback writer are configured. The ordinary
strict default, recall/auto modes and existing tools stay unchanged. The
first semantic candidate accepts only a query and limit. `semanticLimits` is
trusted router construction configuration: defaults 512 JS code units and 20
results, adjustable within the current operator admission ceilings of 8192
characters and 50 candidates. A smaller result budget lowers the implicit
semantic default from 8 accordingly. Shared discovery schema is an envelope;
mode-specific validation and the description preserve lexical limits. Provider,
scope, session, time and other controls are explicitly
rejected, not silently broadened. No lexical fallback follows a failed
semantic request. Semantic coverage is projection-relative, not federation-
wide; this candidate does not qualify source scope or browse compatibility.

The authenticated `/mcp` handler supplies its own request reference to the
callback and requires exact correlation in the response. A separate bounded
wait (30 seconds provisional default, configurable at construction) aborts
its signal on timeout without retry; abort is not proof of backend cancellation.
The dispatcher checks terminal metadata, candidate/group counts and feedback
flag, not independent global rank or complete evidence integrity. It tells
agents to submit the existing single-use feedback protocol after each returned
semantic result. Semantic callbacks are not wired into deployed router
configuration, and no new endpoint or permissions are introduced. A real
transport to the Python operator, authorized READY source scope, durable
eligible-request roster, real feedback readback and host acceptance remain
necessary before advertising semantic mode in production.

## Private semantic transport candidate (#500)

`MaxSimApplication` and `make_application` reuse the existing embedding HTTP
boundary helpers. One fixed authenticated POST `/v1/semantic-search` accepts
only query, limit and the router-issued request_ref. The factory fixes source,
receipt directory, encoder, index and output budgets at construction. No
caller-selected files, collection, generation or credential. Query/limit
admission shares the current Python operator ceilings. Strict bounded JSON
body, no-store responses, sanitized errors and exact correlation are checked.
The ordinary CLI still generates its own reference when none is supplied.

`makeSemanticSearch` is an explicit trusted-router callback with fixed
configured HTTPS endpoint (HTTP permitted only on literal loopback for local
integration), no redirects, existing handler deadline/abort signal and bounded
JSON response (current ceiling 1 MiB plus envelope allowance). Neither this
callback nor the Python application is automatically deployed or exposed.
No router auth, existing App identity, credentials or runtime configuration
are changed. TLS, concurrency, timeout/cancellation behavior, approved source
scope, browse compatibility and durable request/feedback accounting require
actual serving qualification. The existing transport and pilot byte limits are
resource parameters, not permanent capabilities.

Experiment075 connects the real JS MCP handler to the real Python operator
and pinned USER2 over local loopback. Three synthetic distinct texts/four
occurrences, configured limit40/request35, exact independent score/rank/window
parity, real feedback writer and reader against a fake SQL store, exact
feedback replay. This complements experiment074 (actual Qdrant via CLI), not
a claim of a single fully live production chain or real Neon feedback write.
The loopback fixture and server are closed on completion.

Experiment076 qualifies the same tiny MCP loopback fixture with actual lab
Qdrant and pinned USER2, using WSGI request handling on the main Python thread.
The existing Qdrant transport requires main-thread SIGALRM deadline support;
the threaded fake-provider test075 is not evidence that threaded serving is
supported. The single-thread local fixture is not a production server or a
throughput/SLA claim. A real serving configuration must preserve the existing
deadline semantics; do not silently disable the deadline to support threading.
Feedback writer/readback still uses fake SQL in this experiment. Temporary
collection and local fixture removed; no live feedback or private inputs.

## Pilot budgets are not product requirements (#500)

| Layer | Current bound | Classification / reassessment |
| --- | --- | --- |
| MCP query / results | 512 JS units / 20 default maximum | Adjustable rollout configuration; 8192 / 50 current implementation ceilings, not a quality or latency qualification |
| MCP wait | 30 s default, at most 120 s | Adjustable deployment parameter; measure cold/warm latency, queueing and hosting deadlines |
| Python search | 8192 codepoints / 50 candidates | Current admission limits; shares the index candidate ceiling, not the rollout cap |
| Group readback | defaults 256 occurrences / 16 KiB; maxima 512 / 1 MiB | Output resource budgets; explicit complete-group truncation, revisit with pagination and actual consumer response capacity |
| Encoder stream / readback batch | 256 windows per document / 256 per batch | Implementation memory and transport bounds, not a semantic limit on valid history; increasing requires measured resource qualification |
| Private manifest | 150000 documents / 32 MiB | Provisional representation bounds; revisit against growth, RSS and readback time |
| Provider transport | 4 MB JSON body/response, 30 s default timeout, max120 s | Existing transport protections; measure wire size and timing before changing |
| Membership | 64 generations per point | Existing retention bound; qualify retirement/reconciliation before exhaustion |

The 512-token document window and overlap32 are part of the current versioned
representation, not rollout knobs. Changing them requires distinct recipe
identity and compatible re-indexing. Query encoding still uses the pinned
legacy query recipe (head 512 tokens): accepting a longer query string does
not promise full token coverage. Never infer expanded relevance or throughput
from merely accepting a larger request. Scope and provenance, complete window
rosters, immutable digests, verified source and authorization are invariants.
No test sample size is an enduring production policy. Before activation review
these budgets against measured service capacity, and retain explicit refusal
or truncation rather than silently dropping data. The first agent-facing
consumer/feedback pilot was accepted under #500 on 2026-12-05. That
acceptance is a dated serving checkpoint, not approval of a new semantic
default or complete historical coverage. Further retrieval-quality, scale,
paging and hybrid work remains research under #390 and related issues. See
`docs/semantic-pilot-rollout-retrospective.md` before changing the production
path again.

## Configuration

Trusted operator/runtime configuration is supplied through environment
variables, not command-line secret arguments.

Required for refresh and status:

    SESSION_SEARCH_CORPUS=/private/corpus
    SESSION_SEARCH_SEMANTIC_RECEIPT_DIR=/private/semantic-ready
    SESSION_SEARCH_QDRANT_COLLECTION_URL=https://qdrant.example/collections/existing-collection

The receipt directory must be outside the corpus and mode 0700. Path traversal
uses directory file descriptors with O_NOFOLLOW, rejects unsafe writable parent
directories, and validates final ownership/mode before use. On first creation,
each new directory entry is fsynced through its parent before READY can be
reported. READY files and the refresh lock are mode 0600. The CLI never
creates, deletes, resizes or
reconfigures a Qdrant collection; the supplied URL must already bind exactly
one collection. If direct Qdrant authentication is required,
SESSION_SEARCH_QDRANT_API_KEY may be injected by the runtime. The API key is
sent only in the Qdrant api-key header and is never placed in receipts or
diagnostics. Provider credential-injecting proxies may omit it.

Choose exactly one embedding mode for refresh.

Authenticated HTTP boundary:

    SESSION_SEARCH_EMBEDDING_MODE=http
    SESSION_SEARCH_EMBEDDING_URL=https://embedding.example/v1/embeddings
    SESSION_SEARCH_EMBEDDING_TOKEN=runtime-injected-secret

For a local loopback qualification server, plain HTTP is accepted only for a
numeric loopback address, 127.0.0.1 or ::1. Non-loopback HTTP, redirects,
userinfo, query strings and alternate paths are rejected. The bearer token is
not accepted as a CLI argument.

Pinned offline USER2:

    SESSION_SEARCH_EMBEDDING_MODE=local
    SESSION_SEARCH_LOCAL_MODEL=/private/pinned-user2-model

Local mode imports the existing User2Encoder, including its exact model-file
and runtime verification. It does not download model data.

## Use

    python -m session_search.semantic_operator capture
    python -m session_search.semantic_operator refresh --batch-size 128
    python -m session_search.semantic_operator status

The optional --corpus PATH has the same meaning as in the existing corpus CLI.
Batch size is an orchestration chunk bound from 1 to 128; the embedding
contract still limits each actual encoder request to at most eight texts and
one MiB UTF-8.

A successful refresh prints an aggregate READY result, occurrence and distinct
counts, encoded/reused counts, batch count, whether this invocation created
the immutable receipt, and unchanged currentness/evidence labels. Replaying
the same generation reuses verified vectors and the same READY receipt; it
does not overwrite that receipt.

## Private discovery

Use the existing pinned offline USER2 mode and supply the query on stdin.
Search emits private text and occurrence metadata, unlike the aggregate-only
operator commands; use it only in an authorized private consumer.

    python -m session_search.semantic_operator search --limit 8 --max-occurrences 256 --max-bytes 16384

The current generation must have its exact private READY receipt and exact
Qdrant membership. The search uses exact filtered ranking, no ANN, and checks
the current source again under its mutation lock before returning evidence.
The canonical refresh lock serializes search with this operator's refresh
operations; it does not coordinate independently configured writers.
Query encoding is local-only in this first search slice. No source text is
stored in Qdrant. The query vector is sent to the configured collection and is potentially
correlation-sensitive. A real-corpus or real-query cloud transfer requires
its own approved data-handling boundary; this command does not authorize it.

The group budget counts JSON-encoded bytes of the groups array (not the small
outer envelope); occurrence and byte caps admit a ranked prefix of complete
groups, never a partial occurrence list. A truncation can yield zero returned
groups even when candidates exist. Check output_truncated and candidate_count;
TRUNCATED is not NO_SIGNAL. FOUND is discovery evidence, not adjudication.
COMPLETE_PROJECTION describes the verified accepted projection, not the live
provider history; currentness is unchanged. An empty semantic projection is
not proof of absence. A short exact response for a nonempty generation is an
error, not a clean miss.

For each query, source evidence uses one set-based occurrence count for all
ranked candidates, then at most one combined source readback for the
count-admissible prefix. The cumulative raw text-byte lower bound avoids
fetching groups that cannot fit; the original serialized JSON budget is
checked exactly afterward. Missing candidates fail closed even if an earlier
group would truncate the result. No new SQLite index or schema is required.

This conservative first path verifies the complete membership and captures the
source twice for each search. Its cost must be measured before use at scale;
READY is not used as a shortcut around verification.

### Bounded multi-query discovery (#449)

    python -m session_search.semantic_operator search-batch --limit 8 --max-occurrences 256 --max-bytes 16384

Supply a JSON array of nonblank strings on stdin (each at most 8192 code
points; encoded JSON input is bounded). The result is a query_count and
results array, in input order, including repeated queries and empty or
truncated evidence slots. Each result has the unchanged single-search shape.
The byte and occurrence limits apply per query; the sum of configured
group-byte budgets must not exceed 1 MiB. The small outer envelopes are
excluded from this cap, as in single search.

The two full source captures and the exact membership scroll are shared
within a single bounded invocation, not cached across requests. Query
inference remains one query at a time using the same lazy local model;
no change in embedding arithmetic or score tolerance is needed. The
canonical refresh lock covers the batch, and all source evidence is read
under the final corpus mutation lock. A failure anywhere in the batch or
a changed source produces no evidence output for the whole invocation.
This assumes the same cooperative writer boundary as single search; it is
not an independent remote snapshot or a new distributed lock.

This amortizes verification and model load for multi-query investigations;
single-query full-scale latency is not improved by this change. No new
persistent cache, lease, service, default search route or cloud data
authorization is introduced.

### Optional request-local byte witness (#458)

Both search commands accept `--byte-witness`. The default remains two full
captures. This opt-in path binds the fully verified plan to the existing
SQLite byte identity (SHA-256, quiescence and stable file stat during
hashing) plus the complete canonical accepted ledger entry identities.
The witness must agree before and after the first capture under the corpus
mutation lock. The lock is released during retrieval and reacquired before
readback. Only equality with that request-local witness permits reuse of the
plan; a missing, unavailable or changed witness requires the original full
capture and exact plan comparison. The readback remains under the lock.
The same READY and exact membership checks are mandatory.

No witness survives a request or appears in the output. This relies on the
existing cooperative writer contract, not an immutable filesystem, an
external-writer guarantee or provider currentness. Physical byte changes
alone need not change logical identity. The fallback handles such changes
without relaxing the original validation; a changed logical generation or
inconsistent projection fails as before. The opt-in is not a serving default
or a performance SLA. See #60 experiment 049 for full-corpus measurements.

## Opt-in strict continuation (#470)

The initial query uses the same local-only USER2 recipe, exact READY receipt,
Qdrant membership and ranking contract as search. Choose an existing dedicated
owner-private directory outside the corpus and different from the READY
receipt directory. The caller owns its lifecycle. For example:

    mkdir -m 700 /private/query-pages
    python -m session_search.semantic_operator search-start --snapshot-dir /private/query-pages --candidate-budget 20 --page-size 5
    python -m session_search.semantic_operator search-page --snapshot-dir /private/query-pages --cursor CURSOR_FROM_PREVIOUS_PAGE
    python -m session_search.semantic_operator search-close --snapshot-dir /private/query-pages

Supply the initial query on stdin. The first page or any valid cursor can be
replayed; omit --cursor to replay page one. Page and close require only the
corpus and snapshot directory, not embedding or Qdrant configuration. The
candidate budget is 1–50 (default 20); page size 1–10 (default 5), max-occurrences 1–512
(default 256) and max-bytes 2–1048576 (default 16384) limit each page. Byte
counts cover the serialized group array with Unicode escapes, not the outer
envelope. The entire candidate capture must fit 512 occurrences and 1 MiB
serialized groups; if not, SNAPSHOT_CAPTURE_BUDGET fails without publishing a
partial roster. These conservative admission bounds are independent of page
size; ordinary search/search-batch retain their limit of 20. All original occurrences
are retained. If the next complete group cannot fit a page, the result is
BLOCKED_GROUP_BUDGET with its direct session/ordinal/message reference and
exhausted=false, not a skipped result. Use session_read for that evidence, or
close and explicitly start a new capture with larger admitted budgets.

The owner-private snapshot contains ranking/occurrence metadata, references,
text and group digests and sizes, fixed page boundaries, source/recipe/query
identity digests and a fresh snapshot ID; no original message bodies, raw
query or vectors. The output and snapshot metadata are private. It is not an
authentication token, shared store, or protection against a hostile owner.
The snapshot has a nonrenewable 900-second TTL; the same full SQLite and
accepted ledger byte witness must be available before and after the initial
ranking and at each page readback under the existing cooperative mutation
lock. Re-read the representative text via session_read and verify its exact
text and group identities. Captured ranking is not repeated. Any changed or
unavailable witness fails closed; no fallback to historical semantics.
Currentness remains UNKNOWN_WITHOUT_SOURCE_WATERMARK, evidence UNADJUDICATED,
and BOUNDED_CANDIDATES_ONLY exhaustion is not absence from the corpus.

One snapshot per dedicated directory, mode 0600, atomic no-overwrite
publication with readback, file bound 2 MiB. The existing private directory
and POSIX lock mechanisms serialize cooperating start/page/close operations.
No silent overwrite or expiry renewal. Close explicitly removes a validated
snapshot even after expiry; TTL does not itself delete files. A crash during
publication may leave the single bounded .semantic-search-pages.pending file;
new start refuses it. After verifying no active writer, the directory owner
must inspect/remove that exact leftover manually (and close any valid snapshot).
No automatic sweeping or retention service, no storage of source bodies,
no changes to existing search/search-batch, recipe, Qdrant lifecycle or serving.
The accepted-artifact normalizer now also supports an internal opt-in
`ArtifactReadBudget` (#475). Callers must share one budget across
all normalization attempts in an operation. Defaults: 100 artifacts, 64 MiB total
logical compressed input, 64 MiB charged member reads (including repetitions),
16 MiB compressed per archive, 32 MiB declared uncompressed aggregate per
archive, 8 MiB per member and 1024 members. The bounded route accepts STORED
and DEFLATED members, rejects duplicate ZIP/manifest names, checks member
sizes before decompression and charges reads before opening them. The accepted
blob SHA and ledger checks remain in force. A failed operation must not retry
with a fresh budget. These are byte/work limits under existing cooperative
corpus custody, not hard process RSS/CPU limits or a general untrusted ZIP
sandbox. Ordinary ingestion and strict cursor behavior are unchanged.
Experiment 061 measures local normalization parity and peak RSS separately.

## Explicit historical continuation (#477)

Use `search-start --source-mode historical` to bind a captured READY roster to
accepted original artifacts. The default `--source-mode strict` and existing
strict snapshots keep their exact byte-witness behavior. The captured mode
is part of the private snapshot digest; `search-page` follows it without
any silent fallback or mode switch. The same candidate/page, snapshot
admission, private file, TTL and explicit close contracts apply.

For every captured occurrence, select one deterministic original source link
by ascending compressed artifact size and canonical source positions, with
matching source message ID (including null). Require accepted ledger identity,
exact artifact digest and normalized message/source object identity, role,
content type, search class, member and page position. Verify all occurrences,
not just the representative, and exact original text. If the selected link
cannot be verified, or any archive/operation budget is exceeded, refuse the
whole capture/page rather than skip evidence or retry with a fresh budget.
Selection is conservative: no alternate source-link search after failure.

One shared `ArtifactReadBudget` per capture or page, 64 KiB per selected ledger
record; group by artifact and normalize each selected archive once, releasing
its normalized objects before the next. Historical operations explicitly set
512 MiB cumulative charged member reads; all other default limits remain
unchanged (64 MiB logical compressed input, 100 artifacts and per-file bounds).
Experiment 063 justified this provisional work cap: a fixed real diagnostic
of 20 groups/74 occurrences/73 archives required 362608922 charged member
bytes, so 64 MiB correctly refused. The larger bounded arm reconstructed every
group and five bounded pages, with observed process peak RSS117360 KiB. This
is not a hard memory or time guarantee; diverse or repeated source occurrences
can make historical readback slower than strict, and larger rosters can still
fail admission. Both capture and page use the same work limits so an admitted
roster does not gain a smaller read budget on replay. No automatic retry with
expanded limits. Keep only the selected source texts
for the bounded result. Snapshot contains source links and their digests, not
copies of source message bodies or query/vector data. No new cache or store.

Historical pages verify selected accepted artifacts and captured occurrence
links under the corpus lock, not the current SQLite generation. A later
cooperative ingest may leave them readable, but changed or missing selected
ledger/blob/source evidence fails closed. The captured ranking and projected
metadata are not rederived. Results explicitly report
`evidence_scope=CAPTURED_ARTIFACT_READBACK`,
`verification_level=selected_accepted_artifact_readback`,
`projection_currentness=NOT_RECHECKED`. Provider currentness stays unknown.
A blocked group reference is labelled `CAPTURED_PROJECTION`, not a guarantee
that the current projection has the same ordinal. No new shared access,
automatic retention, hard RSS guarantee or production serving activation.

## Private MaxSim-to-Neon source roster (#500)

`session_search.maxsim_source_roster.build_source_roster` binds an existing
MaxSim READY manifest/receipt to an independently observed READY Neon catalog
for the same source corpus. Under the existing operator and corpus locks it
reuses the materializer snapshot and message-ID normalization, recomputes each
Neon generation and verifies the accepted-set identity. It includes every
nonblank dialogue/evidence occurrence, not trace/hidden rows; missing shards
cannot be masked by duplicate content hashes. Exact key and occurrence counts
must agree with the verified MaxSim plan.

The deterministic private result is labelled BOUND, not READY: a generation
binding, a roster digest and locators grouped by UTF-8 text SHA-256, with no
source message bodies, URLs or credentials. Locators and hashes are still
private metadata. This in-memory builder performs no publication, persistence,
Qdrant access, deployment or live catalog observation. The caller must supply
the trusted current catalog, verify live membership independently and retain
generation-pinned source readback. The builder does not activate semantic MCP.

## Existing Azure and Neon connection (#500)

The existing USER2 WSGI worker can serve the same authenticated
`/v1/semantic-search` route alongside embeddings, without another model
instance, process, database or source corpus. Supply the exact encoded
manifest, READY receipt and BOUND source roster as one private JSON document.
Prefer `SESSION_SEARCH_MAXSIM_BINDING_FILE` pointing to an operator-provided,
read-only regular file, bounded to 1 MiB. This is a startup snapshot, not
a hot-reload mechanism. A provider mount may be a symlink to a regular file;
non-regular, missing, malformed, oversized and conflicting configurations
fail closed. The legacy `SESSION_SEARCH_MAXSIM_BINDING_JSON` inline mode
is retained, bounded to 120 KiB (below the Linux 128 KiB single environment
string limit on 4 KiB pages). Configure exactly one source or neither
to disable semantic serving. Provider-specific transport limits still
require separate qualification; a parser limit is not a storage guarantee.
Do not place binding data in a public image or repository. Keep changing
generation files separate from stable access credentials.
Deploy and roll back the image and its binding-source configuration as one
revision pair. Do not send traffic to a pre-file-support image with only a
file binding: its generic embedding health probe does not establish semantic
route availability. Do not set both sources as a compatibility bridge.
Before promoting a file-backed revision, check its actual authenticated
semantic route, then enable the router; before rolling back, disable the
router's semantic mode and restore a qualified image/configuration pair.
For a selected cohort, the roster can
be derived from the existing verified Neon source bundles for independently
observed READY generations, matching every eligible cohort row exactly.
Source bundle and cohort accepted-set identities need not be equal.

The opt-in candidate route uses the dedicated `SESSION_SEARCH_MAXSIM_TOKEN`,
`SESSION_SEARCH_MAXSIM_COLLECTION_URL` and a read-only
`SESSION_SEARCH_MAXSIM_READ_KEY`. It reuses the loaded encoder and MaxSim
membership/matrix verification. It sends only ranked hashes, windows,
scores and source locators, not source message bodies. The existing router
selects this transport when `SESSION_SEARCH_SEMANTIC_ROSTER_SHA256` is pinned,
checks the bound generations against its catalog and reads source messages
through the existing evidence reader. Missing or stale evidence fails closed.
The lexical default and existing journal/feedback remain unchanged.
The current output limits are 256 occurrences and 256 KiB serialized groups;
source-read limits are separate. A truncated prefix is explicit.

These are reviewed source/runtime interfaces, not proof of deployment or
private-data transfer authorization. The private binding must be enrolled
through the existing deployment credential/configuration surface, never
committed to Git or included in the public image. The cloud index must be
qualified independently for that exact MaxSim manifest before activation.
The prior unbound local operator transport remains available when the pin
is absent; production candidate rollout must explicitly set the pin.
The pilot covers only its selected projection, not all federated history.

## READY and failure semantics

The private receipt is deterministic generation identity evidence. It contains
the immutable USER2 recipe, private generation/content/occurrence/accepted-set
hashes, counts, projection verification level and currentness. Operational work
counters such as encoded/reused/batches are intentionally excluded so a
different batching strategy cannot change READY identity.

READY is published with an atomic no-overwrite hard link and immediate
readback. An existing receipt must be equivalent as structured data. Loose
permissions, symlinks, conflicting receipts or an in-corpus receipt directory
fail before any Qdrant mutation. Receipt path ancestors must be owned by
root or the operator and must not be writable by other users, except for
trusted sticky directories. The generation captured by receipt preflight
is also passed into qualification; if the source changes before staging begins,
refresh fails with SOURCE_CHANGED before encoding or Qdrant mutation.

Refresh uses a nonblocking POSIX file lock in the private receipt directory,
so two operators sharing the canonical configuration cannot concurrently stage
the same collection. The local embedding model is instantiated lazily only
after receipt preflight and lock acquisition. The captured generation identity
must still match at the start of staging, otherwise refresh fails before encoding
or Qdrant access. The final source recapture and
READY publication are performed while the corpus mutation lock is held, so a
successful refresh cannot publish a generation that became stale in that
window. The kernel releases the operator lock on process death. The caller must
use one canonical receipt directory for a corpus/collection; this lock does not
grant authority over independently configured runtimes.

If encoding or source verification fails, no READY receipt is published.
Already verified content vectors may remain in Qdrant and are intentionally
reusable on retry. Status returns UNREADY when the current generation has no
receipt or when Qdrant membership differs. Source currentness is never upgraded
by semantic readiness: UNKNOWN_WITHOUT_SOURCE_WATERMARK remains exactly that.

HTTP transport errors are reduced to bounded codes such as EMBEDDING_HTTP_401
or QDRANT_HTTP_403. Numeric loopback embedding endpoints bypass environment
proxies so the bearer token and private source text cannot be diverted through
HTTP_PROXY. The configured timeout is one total request deadline beginning
before response status/headers are opened and continuing through the bounded
body read. The POSIX operator enforces that deadline in the calling thread, so
a timed-out mutating Qdrant request cannot keep running in a detached worker
after the refresh lock is released. A client timeout is not proof that
a remote write has been cancelled. Before retrying an ambiguous write,
the operator must establish that the earlier remote operation has settled
and reconcile its effects. Arbitrary remote bodies, secret values,
source text and filesystem exception messages are not emitted by the CLI
diagnostic path.

## Authority boundary

This module owns no Qdrant collection lifecycle, Azure deployment, public
ingress, Grafana credential, Neon schema, capture transport or serving
promotion. A merge of this CLI does not authorize a full private-corpus cloud
backfill or production semantic activation.

## Generation-bound cloud evidence seam (#500)

The existing JS router provides an internal `readEvidence(locator)` callback
alongside the semantic request reference and deadline signal. Its locator is
from a trusted index/source binding, not agent input: shard, generation,
session, ordinal, message identity and UTF-8 SHA-256. It reuses the existing
single-attempt pinned `session_browse` route. The reader preserves actual
source metadata and coverage, follows bounded opaque cursors, verifies the
complete message and hash, and refuses unavailable, stale or mismatched
source. Same-ordinal earlier messages may be skipped in pinned order. It
never substitutes a current or different message for the indexed occurrence.

Each admitted semantic request receives a fresh reader with a shared page-count
and UTF-8 text-byte budget across all source reads, including skipped text.
Only one read can be in flight per request; concurrent calls fail closed.
The byte budget is checked on identity-valid page text, not wire bytes.
Any read failure closes the reader for the remainder of the request,
including timeout, identity mismatch and budget exhaustion. The default
limits are provisional. A settled or aborted callback cannot start another page;
in-flight browse still has its existing per-attempt deadline (not proof of
server-side cancellation). No new SQL role, direct table access, copied
corpus, or public MCP tool is required. Existing lexical and feedback routes
are unchanged. This source-reader seam does not yet establish a trusted
cloud candidate/source roster or activate semantic mode in production.

## Direct router transport (#500): source-side hash lookup

The direct backend keeps Azure USER2 as an embedding-only service. Qdrant
is a derived vector index; the existing READY Neon source projections own
original text and provenance. The accepted corpus/ledger remains the
underlying source authority. Do not copy every occurrence locator into
Qdrant metadata or scroll the complete generation on each query.

The existing Python refresh operator verifies matrix bytes, exact membership
and unchanged accepted source before publishing READY. Independently verify
the source shards and the actual indexed scope before serving promotion.
The existing router configuration carries only a small qualified descriptor
in `SESSION_SEARCH_SEMANTIC_READY`:

    {"status":"READY","generation":"<maxsim generation SHA256>","distinct":108,
     "coverage":"PARTIAL_PROJECTION",
     "shards":[{"shard_id":"<existing shard>","generation_id":"<READY source SHA256>"}]}

The descriptor is an operator assertion derived from the accepted READY
receipt, not a mutable Qdrant pointer. Use PARTIAL_PROJECTION for a subset;
COMPLETE_PROJECTION requires verified full coverage of the selected catalog
and all of its shards. Changing the descriptor is an ordinary reviewed data
promotion, separate from credential enrollment. Retain the old generation
through rollout and in-flight requests. No distributed transaction or new
metadata service is required.

Use the existing embedding endpoint/token and Qdrant collection/read-key
settings with `SESSION_SEARCH_SEMANTIC_BACKEND=direct`, the existing semantic
enable flag and shard authorization. The direct backend refuses the old
binding/roster pin settings; the legacy HTTP backend remains unchanged.
Use the qualified Qdrant HTTPS 443 endpoint.

Migration 015 adds one ordinary partial expression index to existing
messages, using the immutable pgcrypto text digest in UTF-8. It adds one
bounded reader function to the existing shard role (not direct table access),
served at the authenticated internal /text-lookup route, not a public MCP
tool. Qualify pgcrypto in public, UTF-8 and data-project storage headroom
before rollout. Do not apply DDL to active shards without the normal
reviewed migration path. Deploy compatible shard functions before enabling
the direct router.

Migration 016 updates that same internal reader to return one original text
per hash together with complete occurrence metadata. It adds no index,
table, role or endpoint. Deploy the matching router and shard SQL contract
together; a locator-only response from the previous candidate fails closed.

At search time: encode query, Qdrant exact top-K filtered by pinned generation,
verify selected matrices and compute winning windows, then resolve only those
text hashes inside the pinned READY shards. One request per shard returns
counts and complete groups in rank order, with at most 256 occurrences and
a conservative 262144-byte serialized SQL group budget. The router verifies
each original SHA-256, pinned source identity, counts and metadata, and
enforces its existing final response budget. It does not browse each
occurrence separately. Missing/stale source
or malformed response fails closed. Total occurrence counts and limits are
explicit; a truncated response cannot silently masquerade as a complete
group. Matching duplicate text in the pinned source shards may legitimately
have more occurrences than the encoding cohort. The result states the
indexed distinct count, source shard pins and projection coverage. Do not
upgrade source watermark currentness.

The full membership and independent expected-matrix checks move to
publication; selected matrix digest checks now compare against the derived
point identity, not an independently fetched whole-manifest roster. This
ordinary derived-index trust model does not claim cryptographic proof
against a malicious Qdrant. The previous monolithic pilot can be reproduced
from its accepted historical commit and deployment; no new use of that
metadata path is planned. Do not prune live or rollback bindings or
generations as a side effect of this source change.

On 2026-12-05, a local isolated PostgreSQL 17.12 test on three verified
ChatGPT source bundles resolved all 131,411 eligible occurrences with exact
Python/SQL hash-count parity; the combined index used 6,971,392 bytes and
three 20-hash lookups took 0.715–1.142 ms database execution time. These are
local measurements, not live Neon latency or full Qdrant capacity evidence.


### Bounded MaxSim refresh and restart

Use the existing private accepted corpus, the existing collection and one
shared receipt directory. For a provider whose READY source shards were
independently matched to that corpus, run:

    python -m session_search.maxsim_cli refresh --provider chatgpt --max-batches 1

Provider selection uses the existing artifact-route lineage. It filters
eligible projected sessions without creating a second database. The accepted
set remains the full verified ledger identity, while the occurrence/content
digests describe the selected rows. Unscoped refresh retains its original
meaning. Provider scope applies to refresh/status; the existing local search
command remains unscoped. The serving router receives a separately qualified
scope and exact READY source pins.

Each completed 64-document batch has a private immutable identity checkpoint
in the existing receipt directory. Checkpoints contain no source texts or
vectors. BUILDING is not READY. A bounded invocation stages at most the
specified number of new batches; omitting the bound processes the remaining
batches. Interrupted batches may require recomputation. Completed batches
are loaded on restart, and their matrices are checked again in bounded
readbacks before final publication. Missing matrices are reconstructed from
the same source and expected identity; mismatched bytes fail closed.
Finalization still verifies exact collection membership and unchanged source
and publishes the complete manifest and READY receipt. A completed generation
replay retains the existing full verification/recovery behavior, independent
of the new-batch budget. Do not remove checkpoints or change batch boundaries
while a generation is BUILDING.

    python -m session_search.maxsim_cli status --provider chatgpt

This is a resumable operator mechanism, not a scheduler, automatic serving
promotion or proof of coverage/currentness. A new accepted source generation
may reuse the explicitly selected previous READY manifest. Do not publish a
router descriptor for BUILDING or for source generations not matched to the
actual serving catalog.

### Direct worker source reader

Use the existing restricted Neon `session_search_serving` database role
and its existing `lookup_generation_texts_v1` SQL function. The native
connection URI is obtained through the authorized Neon connection API.
`NeonTextSource` reads the explicitly assigned 1–50 hashes from one pinned
READY shard via the Neon SQL/HTTPS protocol. It uses a parameterized,
read-only transaction, verifies generation/provider/shard identity, counts
and original SHA-256, and continues a truncated suffix. It refuses missing
or unfit groups and malformed responses. No new SQL function, role, bearer,
shard handler or source store is needed.

The controller owns source assignment and final READY publication. Enroll
existing serving-role connection strings in the intended private worker
using the provider's supported secret management; never put the strings
in command arguments, logs, source control or model-visible output. The
Qdrant writer is separate. This adapter does not grant authorization or
publish READY. Keep one writer for the same generation. Authenticated
Azure source access and full worker integration require separate runtime
acceptance before moving an active writer.

## Cloud staging from pinned Neon source (#527, #540)

The existing local refresh and cloud staging use the same content-addressed
matrix identities, generation ID, checkpoint format, membership verification
and prior READY manifest. Cloud staging does not require the SQLite corpus or
call the remote HTTP encoder.

At the existing accepted-source/verified-bundle boundary, call
`maxsim_cloud_refresh.prepare_plan(plan, ready_shards, bundles)` with the
canonical captured provider plan, exact independently observed READY pins
and verified bundle paths. It derives a private, metadata-only plan mapping
each distinct text hash to one exact source shard; it checks accepted-set,
generation, source-manifest, occurrence count and complete content roster.
The producer must already have independently verified the source bundles
against the accepted corpus.
For a full mixed-provider refresh, use
`maxsim_cloud_refresh.prepare_plan_from_corpus(corpus_root, ready_shards, bundles)`.
It captures the full accepted projection, checks that the supplied shard roster
equals the canonical allocation, and independently compares each verified
bundle with the current materialized projection under the same cooperative
source lock. Unchanged historical READY generations remain admissible when
only global accepted-set binding changed; the entire projection identity
(including exact session/message content digest and materializer contract)
must match. Matching counts or distinct text sets alone are insufficient.
The historical source generation pins are retained, not rewritten. The plan
remains private and metadata-only; it does not certify fresh live READY,
authorize a new reader, or activate serving. The digest is an integrity pin, not
authorization. Neither the plan nor checkpoints belong in public Git/logs.

In the existing USER2 Job image (after source acceptance and image rebuild),
with an independently authorized, private durable receipt directory:

    python -m session_search.maxsim_cli cloud-stage \
      --source-plan /private-input/plan.json \
      --plan-sha256 "$EXPECTED_PRIVATE_PLAN_SHA" \
      --max-batches 4

The input directory is separate from the receipt directory. Reuse
`SESSION_SEARCH_MAXSIM_RECEIPT_DIR`, `SESSION_SEARCH_MAXSIM_PREVIOUS_GENERATION`,
`SESSION_SEARCH_MAXSIM_COLLECTION_URL`, `SESSION_SEARCH_MAXSIM_API_KEY` and
the local model path. The legacy file-based diagnostic command binds the restricted Neon reader
for each exact shard via `SESSION_SEARCH_NEON_SOURCE_CHATGPT_0001` (and the
corresponding 0002/0003 names). Keep real credentials in existing authorized
runtime secret references. No new reader permissions are implied.

Cloud staging reads an original only when an independently expected matrix
cannot be reused. It uses the existing checkpoint replay and checks the
complete exact membership before persisting the encoded roster.
`STAGED_VERIFIED` is deliberately not READY: the existing promotion authority
must independently recheck the accepted source and current catalog before
publishing READY/serving binding. `BUILDING` can be resumed on the same
receipt directory. The private filesystem must actually support the existing
POSIX lock and atomic no-overwrite publication; an ephemeral container
filesystem alone is insufficient. Cross-runtime single-writer handover,
durable metadata transport and live Azure Job acceptance remain explicit
deployment requirements, not properties of this code-only change.

### Existing Neon as the durable metadata boundary

For an ephemeral Azure Job, the optional separate
`sql/semantic_refresh/001_metadata_v1.sql` schema stores canonical private
metadata records only. Do not apply it to corpus shards. Select an existing
private database with adequate quota, then separately approve and enroll the
dedicated login and `002_worker_grants.sql`. The latter grants only metadata
SELECT and claim/append/release functions, not feedback, corpus writes, owner
membership or activation. Do not reuse the feedback writer or broaden source
permissions. The logical source route described below replaces the per-shard credential
binding for recurring Azure Job execution.

The accepted-source operator seeds the validated plan
`maxsim-plan-<generation>.json`, prior encoded/READY pair, and any recovered
checkpoint records, using canonical_body and SHA-256 of exact ASCII bytes.
No private plan, checkpoint or locator is committed to public Git. Confirm
independent readback before assigning writer ownership to Azure.
The owner sets the single `semantic_refresh.target_v1` row to the approved
generation and exact plan body digest only when no writer is active. The
database rejects claims and appends outside that approved binding. Never
change the binding while an execution is active. The worker has no rights on
the target table; matrix and manifest identity checks still belong to the
canonical operator and independent promotion authority.

    python -m session_search.maxsim_cli cloud-stage-neon \
      --generation "$TARGET_GENERATION" \
      --plan-sha256 "$EXPECTED_PRIVATE_PLAN_SHA" \
      --max-batches 4

This command requires the explicitly selected metadata database name and
connection via `SESSION_SEARCH_MAXSIM_METADATA_DATABASE` and
`SESSION_SEARCH_MAXSIM_METADATA_URI`. The restricted source and index
credentials remain runtime configuration. It restores only metadata into a
private temporary directory; each newly completed checkpoint is durably
appended and independently read back before another batch begins. No
persistent mounted volume or copied SQLite corpus is needed. The existing
SQL/HTTPS transport remains bounded: large records are read in 500,000 ASCII
character chunks and checkpoint pages are limited. The 48 MiB request cap
is below Neon's documented 64 MB HTTP request cap
(https://neon.com/docs/serverless/serverless-driver). Actual runtime sizes
and quota must still be qualified.

The singleton writer claim is **per collection/database**, not per
generation. A successful bounded execution releases it; any exception after
acquisition retains it, including a lost response. No expiry or automatic
takeover. Recovery requires independently proving the earlier execution has
terminated, reconciling ambiguous remote operations, and explicitly clearing
its exact claim as the owner. Never run the legacy file-lock-only operator
concurrently with this Job. Neither a claim nor the encoded roster grants
authority to activate a generation. Existing accepted-source READY and live
serving promotion gates are unchanged. Bound execution duration including
final matrix verification against the actual Job timeout before enabling a
recurring trigger.

Plan creation also rejects a text that cannot fit the existing complete-group
Neon lookup in any selected shard (256 occurrences, conservative serialized
group budget). This avoids discovering an unrepairable plan midway through
staging. It uses no new shard function or wider privileges.

### Reproducible owner-side plan preparation (#540)

For the next accepted all-provider snapshot, compose canonical source
qualification and delta preflight in one owner-side invocation:

    python -m session_search.maxsim_cli --corpus "$ACCEPTED_CORPUS" cloud-plan-prepare \
      --ready-catalog "$PRIVATE_CATALOG" --catalog-sha256 "$TRUSTED_CATALOG_SHA" \
      --bundle "chatgpt-0001=$BUNDLE_ONE" \
      --bundle "deepseek-0001=$BUNDLE_TWO" \
      --previous-plan "$PREVIOUS_PRIVATE_PLAN" --previous-plan-sha256 "$PREVIOUS_PLAN_SHA" \
      --output-dir "$PRIVATE_PLAN_DIR"

The bundle arguments above are examples: provide exactly one for every
shard in the complete independently observed READY catalog, not just
the changed shards. The private catalog is a JSON object with the sole
key `shards`, a list of pin objects containing `provider`, `shard_id`,
`generation_id`, `source_manifest_sha256` and `state` (READY).
Its trusted digest is SHA-256 of canonical UTF-8 JSON (sorted keys,
compact separators, no ASCII escaping). The caller must establish the
actual READY observations and immutable bundle custody independently;
a digest alone is not evidence that a catalog is live.

The corpus argument is explicit. Under the existing cooperative source
lock, preparation qualifies the accepted projection against every
supplied bundle, including projection-equivalent unchanged historical
bundles. Then it validates the previous plan and computes the aggregate
delta. It publishes only a private immutable
`maxsim-plan-<generation>.json` in the output directory outside the
corpus, with exact readback. The same record is idempotent; a conflicting
existing file fails closed. Stdout carries only aggregate counts, plan
identity and whether the file was created, not the private content-key
roster. No index, model, Neon writer or cloud scheduler is contacted.
The result is a candidate plan and a decision input, not a READY receipt,
a live source freshness claim or authority to dispatch a worker.
Recheck accepted-source and live catalog bindings before deployment.

On 2026-12-13 this command rederived the already accepted full plan
(113708 distinct texts, six shards) from the actual local corpus and
all six verified bundles in 44.26 seconds; exact plan equality,
UNCHANGED_PLAN, zero new/retired keys, and private output readback passed.
Live App coverage and independent Neon metadata matched the accepted
pins before the run. This is a dated no-op measurement, not an
incremental refresh latency guarantee.

### Metadata-only incremental preflight (#540)

Before scheduling an indexing Job, compare the newly qualified plan against
the independently accepted previous plan. Both inputs must be private files
with trusted plan digests, not arbitrary manifests or self-asserted live state.

    python -m session_search.maxsim_cli cloud-plan-delta \
      --source-plan "$TARGET_PRIVATE_PLAN" --plan-sha256 "$TARGET_PLAN_SHA" \
      --previous-plan "$PREVIOUS_PRIVATE_PLAN" --previous-plan-sha256 "$PREVIOUS_PLAN_SHA"

The command validates both complete plans and reports aggregate counts only:
shared, new and retired distinct content keys, occurrence delta and identity
change, accepted-set change, added/removed/changed/unchanged shard pins and
reassigned shared keys. No source-text fetch, encoder, Qdrant request, Neon
writer claim, or write occurs.

- UNCHANGED_PLAN means exact plan equality (not merely equal content keys).
  Skip scheduling a new generation only when independent metadata and serving
  readback establish that this exact plan is already READY and active. This
  preflight is not a live health or matrix audit and must not hide a missing
  or degraded existing generation.
- REFRESH_REQUIRED means a different qualified generation. Shared keys are
  prospective reuse candidates, not verified present matrices. Pass the
  previous accepted READY generation to the existing staging operator, which
  retains exact matrix verification, membership and checkpoint contracts.
  Even occurrence-only changes may require new membership and source pins.
  Retired keys are excluded from the new generation, not automatically deleted.
- CLOUD_DELTA_GENERATION_CONFLICT rejects a changed plan binding with the
  same generation identity. Do not overwrite immutable plan/checkpoint names
  or infer that a changed shard assignment is safe.

The comparison is metadata-only; it does not qualify source bundles, establish
READY, automatically dispatch a Job, or eliminate full-vector transfer during
new-generation membership verification. It requires no new service or role.

### Provider-neutral source boundary (#540)

The metadata plan can cover multiple providers. Its ordered distinct roster
deduplicates across all selected shards; all pins and occurrence counts remain
bound to the accepted source. A single-provider plan is not whole-corpus
coverage. The existing per-shard bundle checks still require exact accepted
set identity. Historical unchanged provider generations require independent
projection equivalence evidence before inclusion in a new accepted plan.

The logical router reader and server are implemented, tested candidate
transports, not yet deployed. They reuse original text and occurrence
validation; stale or mismatched bindings fail closed. Do not substitute
existing App or shard authorization for this capability. The direct Neon
file-based CLI remains a diagnostic route; no automatic fallback from a
rejected logical-source request. No live authority changed.

The recurring `cloud-stage-neon` path uses only
`SESSION_SEARCH_INDEX_SOURCE_URL` (the trusted Router /index-source endpoint)
and `SESSION_SEARCH_INDEX_SOURCE_TOKEN` for source transport. It does not
read per-shard database credentials. The normal serving catalog resolves
physical source endpoints and exact READY generation pins. The Router
route is disabled by default; enabling it requires a distinct worker bearer,
`SESSION_SEARCH_INDEX_SOURCE_ENABLED=true` and the explicitly enrolled
`SESSION_SEARCH_INDEX_SOURCE_DATABASE_URL` for the dedicated
session_search_index_source_reader login in the existing metadata DB.
The Router and Job must agree on SESSION_SEARCH_MAXSIM_METADATA_DATABASE;
the connection URI must name that exact database.
No feedback role or App bearer is reused.

Apply 003_index_source_v1.sql and the additive 005_metadata_hardening.sql
as owner after independent review; enroll the
reader separately using 004_index_source_reader_grants.sql and exact database
CONNECT only. With no writer active, the owner invokes
semantic_refresh.bind_index_source_v1() on the approved target to derive
the indexed authorization roster from the immutable plan. Verify the count
and exact plan binding. The reader can execute only a boolean authorization
function, not select the roster, metadata, feedback, or change writer/target
state. Requests require an active claim, current approved plan, exact READY
catalog pin and a bounded subset of assigned hashes. No request chooses an
upstream URL. Returned source bodies are verified by the shared semantic
lookup validator; only the original text, hash, counts and minimal source
pin per occurrence leave this internal route. A future shard or provider
changes the catalog and approved plan, not the Job secret list.

For explicitly selected, previously checkpointed (not READY) generation reuse,
pass both --reuse-generation and --reuse-plan-sha256 to cloud-stage-neon.
The prior immutable plan and contiguous checkpoint roster are checked before
claiming the writer. Shared expected identities must agree with the prior
READY manifest; only target keys are retained. The existing MaxSim index
verifies the live matrix and target membership before reuse. These receipts
do not promote either generation to READY.

A missing or stale plan binding, failed authority check, wrong source reply,
or ambiguous remote mutation fails closed. All changes to live authorization,
target binding, runtime image and serving activation remain independently
qualified deployment steps.

Before recurring deployment, define bounded owner-only retirement of obsolete
derived authorization rosters after rollback retention; do not delete the
immutable source plans, receipts, or current/rollback bindings. Qualify actual
cloud transport latency and Job duration independently of local SQL timing.

### Owner-observed bounded dispatch (#540)

After preparing the candidate plan, use the existing operator with a fresh,
independently collected private owner observation:

    python -m session_search.maxsim_cli cloud-refresh-neon \
      --source-plan "$TARGET_PRIVATE_PLAN" --plan-sha256 "$TARGET_PLAN_SHA" \
      --previous-plan "$PREVIOUS_PRIVATE_PLAN" --previous-plan-sha256 "$PREVIOUS_PLAN_SHA" \
      --owner-observation "$PRIVATE_OWNER_OBSERVATION" \
      --observation-sha256 "$TRUSTED_OBSERVATION_SHA" --max-batches 4

The private observation must be collected by the authorized owner from the
actual current target binding, accepted READY metadata and current source
catalog, not constructed from a proposed plan alone. Its fields are:

- observed_at: timezone-aware ISO 8601 timestamp of the observation (at most
  five minutes old, no future timestamps); all constituent observations must
  be fresh at collection time.
- target_generation, target_plan_body_sha256, previous_generation,
  previous_plan_body_sha256: exact independent metadata identities, using the
  existing canonical ASCII record body digest, not a local file-byte digest.
- previous_ready_verified: true only after exact plan/manifest/READY binding
  has been independently verified.
- writers: integer count of unresolved writers (must be zero).
- catalog: sorted exact independently observed target READY shard pins, with
  provider, shard_id, generation_id, source_manifest_sha256 and state.
- serving (required for unchanged plan): actual recent successful semantic
  response fields status=FOUND, coverage=COMPLETE_PROJECTION, indexed_distinct,
  sorted source_shards (shard_id/generation_id) and exact request_ref. The caller
  must preserve the separate feedback requirement and independently check the
  source pin provenance. A host timeout is not a successful serving witness.

The observation digest uses the canonical UTF-8 compact sorted JSON encoding,
as for cloud-plan-prepare's catalog. The observation is trusted owner evidence,
not a new authorization, signature, transactional lock or independent
attestation generated by this CLI. The target must already be approved and
bound; this command never seeds records, changes bindings, clears another
writer, enables a schedule, or activates serving. Keep owner collection and
dispatch serialized with existing lifecycle operations. The existing worker
still validates the plan and acquires its scoped claim before writing.

Exact unchanged plan plus matching READY and serving observation returns
NO_DISPATCH without constructing metadata, source, model or index clients.
Changed already-bound plan calls the existing worker with the explicitly
selected previous generation and positive batch limit. It also opts into
both complete-receipt guards: READY_RECEIPT_PRESENT or
ENCODED_RECEIPT_PRESENT means metadata-only, not a fresh vector audit or
publication. An already complete but unpublished encoded roster needs owner
verification/promotion, not a new unbounded staging pass. A second check after
claim acquisition closes the race with a just-completed writer; only the
newly acquired claim is released on that metadata-only return. A stale or
inconsistent observation, unavailable serving for the unchanged path, or
unresolved writer fails closed. External runtime/traffic ceilings, actual
execution supervision and owner publication gates remain required; max-batches
is a checkpoint bound, not a billing or wall-clock guarantee.

On 2026-12-13 the actual accepted prepared plan, exact live Neon READY/target
readback, App catalog and successful App semantic observation yielded
NO_DISPATCH for 113708 documents with no worker or backend construction.
A preceding App call timed out (#539); its server-side FOUND receipt was
not substituted for delivered serving evidence. In isolated tests, a
changed source completed after checkpoint restart with three reused texts
and one newly encoded text; no READY record was invented.

### Explicit READY replay guard (#540)

For an already qualified target, the owner-controlled bounded worker may
opt in to `cloud-stage-neon --skip-ready` (all normal required generation,
plan digest and max-batches arguments still apply). The worker validates
the immutable target plan and, if its READY record exists, validates the
complete encoded roster against that plan and compares the exact READY
record to the canonical receipt. It then returns READY_RECEIPT_PRESENT
with verification_level=plan_metadata_only. No source-reader, encoder,
Qdrant, checkpoint replay, writer claim, or mutation occurs on this branch.
If READY is absent, the original bounded staging path runs unchanged; an
inconsistent READY/manifest fails closed. Without the opt-in flag the
original full verification/staging behavior is preserved.

This is a defense against expensive accidental replay, not an activation,
health, source-freshness or current-target attestation. Before dispatching
or skipping a job, the owner must still check the accepted source plan,
current target binding, unresolved writer state and actual live serving
evidence. Do not clear an abandoned writer on the strength of this receipt,
or interpret missing READY as permission to bind a new target. This guard
does not replace the cheaper owner-side cloud-plan-delta decision.

On 2026-12-13 a restricted read-only invocation against the existing
accepted metadata store returned READY_RECEIPT_PRESENT for all 113708
documents, with 58 read-only metadata calls, 27804385 canonical metadata
bytes and 48.396 seconds elapsed. A read-only adapter denied writer claims,
append/release, checkpoint replay and all backend factories. This is a
dated observation, not a cheap polling recommendation or proof of active
serving. No new cloud job was started or worker image deployed.

### Explicit accepted local source for a persistent operator (#540)

The existing bounded `cloud-stage-neon` command also accepts
`--local-source-corpus /private/path/to/accepted-corpus`. This is explicit
operator mode, never an automatic fallback after a rejected Router request.
Use the exact already accepted local snapshot matching the complete
Neon-bound source receipt, generation and key roster. The canonical capture
takes the corpus mutation lock (the private directory must permit the lock)
and validates the accepted ledger/projection. Immutable original text is
captured once into memory; the readers serve only the approved plan's exact
shard-assigned keys, in bounded batches. Mismatch fails before acquiring the
remote writer claim. This path does not require the Router worker bearer
or per-shard credentials. It does not change remote writer/append/readback,
checkpoint/manifest, model/recipe or serving acceptance contracts.
No automatic fallback to local or remote sources. Do not mount or disclose
private corpus files outside their authorized runtime.

For an accepted persistent runtime, select a bounded continuous invocation
according to the measured compute, memory, disk and network budget; do not
replay hundreds of small ephemeral jobs. Each durable checkpoint still
uses the existing Neon append/readback, and ambiguous failures retain the
claim for explicit reconciliation. Currentness against the live accepted
catalog, READY and promotion remain separate checks. This source option is
not itself a deployment, performance or quota acceptance.

### Bounded Qdrant transport within canonical cloud checkpoints

Cloud staging groups matrices for transport (at most 256 windows and
128 document keys per request group), with the original 64-document
checkpoint boundaries unchanged. Each matrix is encoded by the unchanged
per-document stream. Existing vectors are fully verified before membership
updates; missing trusted matrices may be reconstructed only if the
computed identity agrees. No batch checkpoint is committed until every
group has completed and passed full matrix and membership readback.
A partial write or ambiguous response is not a completed checkpoint;
the existing fail-closed remote writer claim is retained. The next
authorized recovery must reconcile ownership and resume the canonical
checkpoint protocol. The existing per-request JSON size/response guards
remain in force. This reduces round trips, not the underlying vector
byte volume. No recipe, source authority, or serving promotion change.

### Lossless Qdrant response compression (#540)

The Python Qdrant HTTP transport negotiates gzip responses with
`Accept-Encoding: gzip`. An uncompressed response remains valid.
Compressed wire bytes and decoded JSON are each limited to the original
4,000,000-byte response ceiling. The decoder accepts one complete gzip
member, rejects truncated/corrupt streams, trailing data and unsupported
encodings, and retains the existing total HTTP deadline and strict JSON
parser. Request bodies are unchanged; the Neon and embedding clients do
not opt into this compression. Full vector/digest and membership
verification are unchanged.

Read-only measurements on the accepted production collection on
2026-12-13: 16 matrices, 117,148 uncompressed versus 51,081 compressed
response-body bytes. A separate 64-matrix / 85-window sample using the
changed transport and independently saved prior READY matrix identities
returned 435,389 versus 188,108 bytes (56.8% reduction). All 64 matrices
passed the canonical expected-identity and current target membership
checks in both arms; decoded rows were exactly equal. No vector or
membership writes were performed. These are bounded response-body
measurements, not whole-job traffic, provider billing, or latency
guarantees. The production serving runtime was not changed by this test.

The improvement reduces the bytes needed for repeated full matrix reads,
not their count or the cost of new-generation membership verification.
It neither relaxes checkpoint validation nor substitutes metadata-only
checks for full readback. The existing pinned worker image must be
updated and independently qualified before a recurring cloud job can
benefit from the change.

### Semantic request phase tracing (#539)

The direct MaxSim router records six fixed child spans under the MCP
request: `session_search.semantic.journal_admit`, `embedding`, `rank`,
`matrix_readback`, `source_lookup`, and `journal_finish` (all prefixed
with `session_search.semantic.`). Skipped phases are absent, not
zero-duration observations. The journal spans measure the bounded journal
calls; embedding includes HTTP wait, body read and vector validation;
rank includes exact Qdrant query and result validation; matrix_readback
includes batch reads and verification; source_lookup includes parallel
source requests and merge validation. Compare phase boundaries to the
parent request, not the sum of all remote nested spans.

Only traceparent is propagated on existing owned embedding and source
HTTP requests. Qdrant receives no new trace headers. The fixed span
names, request reference and outcome carry no private query, text, URL,
credential, exception message or baggage. Existing deadlines, result
validation and journal obligations remain unchanged. The disabled
telemetry path executes the original operation without propagation.
For failures, inspect the phase status and existing terminal journal;
an abort or missing exported span is not proof of a backend result.

Use Tempo's exact request_ref and parent/child identities to verify
the actual deployed router and embedding spans. Runtime/platform ingress
may alter parent propagation, so matching time windows alone do not
establish exact cross-service correlation. The encoder's independent
model-load span is a startup event and need not be a child of a request.
Do not infer cold-start causes or alter scaling from a synthetic test.
