# Qualified semantic generation operator CLI

This is the operator seam for the cross-generation reuse contract qualified
under #412. It does not replace lexical Session Search, does not make
embeddings source authority, and does not activate production serving.

The command has five operations:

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

Capture, refresh and status stdout is aggregate-only. It contains no source text, session/message IDs,
generation hash, content/occurrence/accepted-set hashes, vectors, credential
values, endpoint URLs or local paths. Corpus-derived digests remain
correlation-sensitive private state inside the READY receipt.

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
