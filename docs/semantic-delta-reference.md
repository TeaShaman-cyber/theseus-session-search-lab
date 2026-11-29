# Semantic delta reference experiments (issue #59)

Session Search already imports and normalizes captures, preserves accepted
artifacts, assigns conversations to branches, rebuilds the SQLite projection,
and materializes Neon generations. Its local session reader and pinned Neon
session_browse read the selected conversation. No new reader is needed for
these experiments.

The three tests in tests/test_semantic_delta_reference.py exercise the existing
official ChatGPT export adapter and cumulative ingestion. The reference oracle
is the existing semantic_snapshot and full verify/rebuild, not a second
production projection. The test-only routing candidate uses the canonical
build_official_families and route_artifact functions. It reuses old routes
outside changed family evidence and compares against plan_projection_routes
on the whole accepted set.

Results:

- A repeated export with a different selected current leaf creates four new
  artifact identities in the two-conversation fixture. Provenance grows.
  Projected conversation contents and the canonical Neon source projection
  digest stay unchanged, although accepted-set digest and generation change.
  No old route requires reevaluation in this fixture.
- A single-leaf family later develops another branch. Its previously accepted
  official artifact and raw capture must be considered again. A message from
  the old raw capture moves from the base to the alternate branch; the
  unrelated stable family retains its contents and routes. The scoped route
  candidate agrees with the full planner.
- A changed message time can leave the family routing evidence entirely
  unchanged, but alters the projected conversation. A conversation absent from
  the newer export remains in the cumulative accepted corpus. Routing equality
  is not analysis equality or permission to skip a conversation.

All fixtures compare the final complete semantic snapshot, including artifact
and source links, with a fresh rebuild. The test comparison of conversation
contents excludes custody fields (accepted times and title-source artifact);
it is a conservative reference for content, order, title and coverage, not a
definition of all future Dreaming task dependencies.

This is a correctness experiment, not an incremental writer or speedup.
The candidate still computes old and new official families and full old
routes from in-memory normalized artifacts. It does not persist state or
optimize normalization, provenance registration, projection updates,
verification or transport. Tests are synthetic and use the existing Neon
manifest generator, not a new cloud deployment. An actual optimization must
preserve provenance, coverage, exact message identity and canonical rebuild
equivalence, including multimodal promotion and anonymous identities.

Next: reuse the existing family routing dependency and manifest/refresh path
in #59 to record changed projected conversations after accepted refresh.
Separate metadata/provenance-only changes from content-dependent analysis
work; verify affected closure against the existing rebuild oracle before
changing refresh behavior. Read selected history through existing readers.
Do not infer freshness or source completeness from a changed generation.

## Optional report from the existing import

The normal official-export importer now optionally returns a
`session_delta` object:

    python3 -m session_search.chatgpt_export EXPORT.zip --corpus CORPUS --report-session-delta

The default invocation and import result remain unchanged. While holding the
existing mutation lock, the reconciled import compares the old projection and
the already constructed candidate using the existing canonical session and
message stream queries. Hashes are per session; content, order, role, type,
message identity, time, title and coverage participate. Artifact custody and
acceptance times do not. There is no additional persistent index or new
rebuild for the comparison. The opt-in costs two sequential projection
scans (one for bootstrap), plus small per-session digest state.

The report returns sorted added/changed/removed session IDs, previous and
current accepted-set digests, baseline verification level, and explicitly
unknown source currentness. BOOTSTRAP denotes an uninitialized local corpus,
OBSERVED a comparison against the existing integrity-checked projection,
NO_NEW_ARTIFACTS an exact import replay, and BASELINE_UNVERIFIED means the
old projection was not verified and the lists are null. The existing final
derivation verification remains required for a newly published import.
A failed comparison aborts before ledger publication. The old projection's
integrity check is not a proof of its full derivation; OBSERVED is deliberately
not an authoritative complete source feed. Provenance-only additions may
require work for consumers whose task depends on provenance.

The report is an ordinary command result, not a durable delivery receipt.
If a caller loses it after successful publication, an import replay cannot
reconstruct the prior transition. It must not acknowledge a Dreaming cursor
or conclude that no pending analysis exists. Durable handoff and exact
source-to-serving-generation binding remain separate acceptance requirements.
No raw message bodies are returned; session IDs and accepted-set digests
still need private custody. No change to Neon schema, serving endpoints,
source permissions or model inference.

## Recovery from a retained accepted-membership receipt

`accepted_membership.rederive_session_delta(corpus_root, previous, scope=...)`
uses the existing #339 membership receipt and canonical corpus rebuild code.
Under the existing mutation lock it validates the prior receipt against the
current append-only ledger, including each retained ledger-entry digest. It
requires full current corpus derivation verification. It reconstructs the
prior accepted subset into a temporary SQLite database, verifies that
projection against the subset, and uses the same content comparison as the
optional import report. The temporary database is removed; the current
projection and accepted ledger are not replaced. Results include the current
membership receipt captured under the same lock.

REDERIVED describes a comparison of two accepted sets under the **currently
running code**, not proof that the historical executable had the same
normalization or that a consumer previously processed that subset. Receipts
must remain in trusted custody. A consumer must independently bind the
analysis contract/version and exact previously processed evidence; it must
not acknowledge its checkpoint merely because this comparison succeeds.
The operation does not prove source currentness or the currently served
Neon generation. It performs a full current verification/rebuild and, if
accepted membership changed, a historical subset rebuild. When the exact
validated artifact and ledger-entry membership is unchanged, the already
verified temporary derivation is the historical baseline under the current
contract. Reuse it within the same corpus mutation lock, before its cleanup;
still compare both projections' actual content fingerprints. No audit,
fingerprint comparison or receipt field is skipped, and no previous receipt
alone proves the current projection. This remains a rare recovery/reference
path, not an incremental writer or proof that the worker has no pending work.
A corrupt projection, invalid membership, wrong scope, or lock conflict fails
without a successful delta report.

Tests reconstruct the lost report from actual synthetic accepted exports,
compare it with the original import report and ensure that the corpus is
unchanged. Negative cases exercise wrong scope, tampered receipts, a busy
corpus and a projection with text not derived from accepted evidence.
No private corpus access or new storage service.


## Scoped replay experiment: closure over old and new route identities

A research-only SQLite copy/replay prototype in
tests/scoped_projection_reference.py computes the connected closure in the union
of old and new artifact routes. Vertices are exact accepted and projected session
identities, not string prefixes. Artifacts are edges (with both old and new
endpoints retained). New artifacts and changed routes seed the closure; incident
artifacts and their endpoints are included to a fixed point. This conservatively
includes accepted-only session stubs and collisions across nominal families.
6,561 small graph inputs agree with an independent repeated-set-expansion oracle.

On a disposable backup of a fully verified synthetic baseline, the prototype
removes the closure's FTS entries using their original text, deletes dependent
rows in foreign-key order, and replays all affected artifacts in canonical SHA
order with the existing writer. It recomputes metadata and ordinals only inside
the closure. Exact parity with full reconstruction is checked using all canonical
semantic streams, FTS statistics, source links and row counts. An injected replay
failure removes the disposable candidate and leaves the baseline unchanged.
Outside-closure message row IDs are retained in the sparse reroute fixture.
No production API, writer, receipt, checkpoint or schema is changed.

Paired local measurements on a synthetic approximation of the #59 family
distribution (148 unchanged / 4 changed / 26 new; initial 300 branch artifacts,
not the real export's 303) compare candidate construction after the full route
plan is known, including the SQLite backup in the scoped case. One warmup and
five alternating pairs; full verification and semantic comparison are performed
after each timed construction and excluded from timings.

| Input shape | Combined artifacts | Full / scoped replay count | Full / scoped median ms |
|---|---:|---:|---:|
| Only 4 changed + 26 new families supplied | 360 | 360 / 64 | 118.681 / 47.979 |
| All 178 families supplied in repeated export | 656 | 656 / 656 | 293.197 / 318.277 |

All candidates match the full semantic oracle. The sparse case has one negative
elapsed-time pair; the repeated-export case has three. These are construction-only
synthetic samples, not production or end-to-end refresh speedups. Route planning
and full verification still scan the accepted set. A provider snapshot changes
custody even if normalized conversation content is identical, so this closure
alone degenerates to full replay for the common complete-export case. Do not
adopt it as a universal incremental writer. Next research must distinguish
custody-only additions from changed canonical messages/FTS, while preserving
canonical SHA-order merge behavior (including anonymous identities, title/time,
multimodal promotion and lineage conflict checks), full oracle parity and
recovery/transaction boundaries. Dreaming intake and checkpoint authority remain
independent.

## Custody-only additions: hybrid reference

The follow-up test-only candidate in tests/custody_only_reference.py reuses
the existing artifact/page/source writer on a verified synthetic copy. A new
artifact is eligible only when its projected identified text messages match
the existing rows exactly (including role, class, canonical hash, time and
provider order), the relevant old artifacts also contain only identified,
unlinked official-export text messages, and the old routes are unchanged.
New or unsupported evidence and route changes seed the existing union-graph
closure. Those components are reconstructed canonically; remaining new
artifacts add custody to existing rows. Metadata is recomputed, including
title choice and coverage. Temporary SQL triggers prohibit message mutation
during custody-only insertion. The unchanged-only fixture checks physical
message and FTS shadow-table rows, not only content fingerprints. This
classification does not mean title or coverage is unchanged, or imply a
Dreaming acknowledgement.

Ten focused cases cover repeated export, new branches, edited messages,
timestamp correction, title recomputation, raw and linked multimodal
fallback, same-ID conflict, unaffected unsupported evidence, write failure
and pre-existing destination. Full semantic/FTS parity is the oracle.
The initial candidate performs eligibility reads after route planning.
A second candidate collects the same eligibility while computing the
canonical route plan, avoiding redundant normalization reads. Neither
variant changes production code or stores reusable validation flags.

Synthetic 148/4/26 family distribution, one or three prior snapshots,
one warmup and five alternating pairs per variant and shape:

| Prior snapshots | Total artifacts | Full replay / hybrid replay | Custody-only additions | Full / hybrid median ms (construction only) |
|---:|---:|---:|---:|---:|
| 1 | 656 | 656 / 64 | 296 | 269.386 / 420.948 |
| 3 | 1256 | 1256 / 72 | 296 | 536.923 / 544.949 |

The initial variant is not adopted: fewer replayed artifacts did not
establish a time saving. Integrated planning plus construction (both
sides include route planning) gave these separate measurements:

| Prior snapshots | Full / integrated hybrid median ms |
|---:|---:|
| 1 | 689.235 / 668.773 |
| 3 | 1235.825 / 1018.419 |

All measured and warmup candidates passed the independent full semantic
oracle; each hybrid added 592 source links. Individual paired savings
for integrated planning range from -376.76 to 133.92 ms and -54.87 to
543.94 ms respectively. Timings include copying the baseline and
eligibility checks but exclude the final full audit, independent parity
check, ingestion and publication. Prior membership is an independently
verified frozen synthetic input. The result establishes feasibility of
avoiding message/FTS rewrites for a conservative class; it does not
establish end-to-end production acceleration or warrant replacing the
existing writer. Retain both positive and negative results. Next isolate
the dominant costs under larger message-rich fixtures and measure the
entire refresh, including the existing final full audit. No new
persistent index, API, checkpoint, source authority or deployment.

## Plan-local official artifact reuse

Full audit profiling of 160 synthetic accepted artifacts (4,000 messages,
8,000 source links) identified two distinct costs: exact comparison of the
SQLite/FTS streams and repeated normalization during route planning. Batching
exact SQL comparison reduced comparator overhead but did not establish a full
audit speedup; that candidate is deferred (#60).

The route planner already materializes official artifacts to build the family
evidence. It now retains those objects until their own route is computed,
releasing each in canonical SHA order. Nonofficial entries are still read
individually. This changes no route predicate or schema. The independent
projection replay reopens and validates every accepted artifact, and both
projection integrity checks and the exact semantic comparison are retained.
No persistent cache, external receipt, or new permission is involved.

The focused tests check exact route equality, one normalization per plan
entry, two normalizations per simple official entry in a full audit instead
of three, rejection of incomplete official families, and corruption after
planning rejected during independent replay. Linked multimodal reconciliation
can still require additional source reads; this is not a global two-read bound.

On the synthetic fixture, five alternating pairs per text shape reduced the
median route planning time from 401.0 to 238.6 ms (short) and 704.8 to 334.4 ms
(long). Complete audit times were noisy; a separate long-text repeat measured
median process CPU time 4128.2 to 3714.2 ms with three negative paired CPU
differences. Three alternating tracemalloc pairs on the long-text plan observed
peak Python allocations 17,897,024 vs 17,898,552 bytes; this is not a whole
process RSS measurement or proof for arbitrary corpora. Adoption is motivated
by removal of duplicate normalization work with negligible measured plan
allocation overhead, not a claimed reproducible whole-audit speedup. All
full-audit receipts matched. Synthetic measurements and reproduction in #60.
Dreaming intake and checkpoint semantics are unchanged.

## Independent component replay: local equivalence is not a full audit

A research-only reference in tests/partition_audit_reference.py computes the
canonical global route plan from accepted blobs, then partitions the graph
of exact accepted and projected session identities into disjoint connected
components. Components may be packed together, but never split to meet a
soft artifact-count cap. Each partition is reconstructed using the global
route plan, not route claims taken from the current projection. The test
oracle compares the exact multiset union of relational streams, FTS token
positions and document sizes against the current projection, checks config
and definition per partition, total FTS row count, and disjoint/exhaustive
artifact and session identities. Each replay also passes structural checks.

The reference deliberately materializes the canonical streams in memory,
unlike the production streaming full verifier. Its success is named
LOCAL_STREAMS_EQUAL_GLOBAL_STATS_UNCHECKED, not VERIFIED. It does not
provide independently planned routes, bounded-memory production checks,
or permission to omit validation of other accepted artifacts.

A counterexample demonstrates why local stream equality is insufficient:
alter the global FTS statistics blob while leaving all local streams
unchanged. The partition oracle still reports local equality, but the
canonical full verifier rejects fts_global_stats. On the tested SQLite
3.53.1 fixture the native FTS5 integrity-check also did not detect this
particular global-statistics mutation. This is not a claim that native
integrity-check is generally ineffective. Full audit remains necessary.

Ten focused tests cover shared accepted/projected identities, soft cap,
empty projection/config, rerouted raw evidence, corrupted message text,
FTS tokens, global statistics, source object identity, current route
reason, and corruption in an artifact outside the first partition.

Synthetic paired comparison on 160 accepted artifacts, 80 sessions,
4,000 messages, 8,000 source links and four partitions of 40 artifacts:
one warmup and five alternating pairs per text shape. Both operations
include all source normalization, reconstruction and their respective
comparison checks. Their claims differ.

| Repeated text units per message | Full audit median wall ms | Partition oracle median wall ms | Full / partition CPU ms |
|---:|---:|---:|---:|
| 10 | 995.232 | 1199.859 | 994.616 / 1193.629 |
| 40 | 1884.925 | 3030.699 | 1879.229 / 3020.579 |

Nine of ten paired wall-time differences favor the existing full audit.
The experiment does not establish that every possible streaming or parallel
partition algorithm is slower; this particular sequential reference has
higher cost and weaker coverage. Do not adopt it as a replacement for the
full verifier. The existing bounded shard gate has a different, explicitly
limited claim and remains unchanged. Future affected-component verification
requires an independently justified unchanged-state baseline and retained
global invariants, not simply concatenating local success reports.

## Exact import replay: avoid repeated whole-database integrity scans

The existing exact replay path (no new artifact SHA) validates accepted
blob bytes and projection structure with _verify_projection, then verifies
each input artifact's membership on one connection under the mutation lock.
Previously each membership check repeated PRAGMA integrity_check on that
same database. Keep the first post-connect scan, including after the existing
legacy schema migration in _connect_corpus, and defer only the subsequent
redundant scans. Every input still gets its individual blob, ledger,
projection and route checks. No input means no post-connect scan.

This does not promote exact replay to a full semantic derivation audit.
The existing batch_verification VERIFIED on this branch denotes projection
integrity, as distinguished by session_delta.baseline_verification. In a
synthetic counterexample, changing message text while retaining metadata
and FTS row counts still allows COMPLETE / NO_NEW_ARTIFACTS on exact replay;
verify_corpus independently detects the message mismatch. Do not interpret
a successful no-op replay as proof of message derivation or a Dreaming
checkpoint. Full audit and the newly published import path are unchanged.

Synthetic 30-message single-branch conversations, one warmup and five
alternating paired complete replay calls per fixture. Exact former behavior
is reproduced by enabling the integrity check on every membership call.
All receipts match, the projection is unchanged, and the independent final
full audit succeeds.

| Accepted input artifacts | Old / new post-connect scans | Old / new median wall ms |
|---:|---:|---:|
| 40 | 40 / 1 | 200.292 / 110.969 |
| 160 | 160 / 1 | 2301.267 / 405.278 |

All ten paired elapsed differences favor the candidate. These are synthetic
no-op imports, not full refresh benchmarks. Five focused tests cover
scan counts, empty inputs, first integrity failure, later membership
failure and post-connect schema migration. No new persisted verification
state or change of verification level.

## Multimodal lineage lookup: index the already-read source

The linked-projection writer previously normalized an earlier official source
ZIP again for each message whose lineage needed checking. On a fixed source
artifact, the lookup is a filter by (message_id, canonical_message_sha256),
followed by collection of non-null source digests. A per-writer-call bounded
LRU (eight source artifacts) indexes exactly these pairs and sets. It retains
only identities and digests, not normalized message text. Source membership
is still read from the current projection for each row, and the source
artifact is normalized and its content address checked when indexed. A
read failure or conflicting lineage remains a rejection. Neither the
existing per-row lineage cache nor the promotion, time/order merge,
provenance insertion, routing and full audit contract is replaced. There is
no cross-call cache or persistent index. The existing immutable-accepted-blob
and cooperative mutation boundary applies.

The independent Lean 4.28 specialization in the #59 research receipt proves
pointwise list-index/filter equality and concatenation of source results
(standard propext axiom; no sorryAx). This is an abstract lookup lemma,
not a proof of SQLite transactions or the complete writer.

Measurements use actual retained source artifacts from accepted corpus
#327, not invented performance fixtures. A selected complete family of
three artifacts (76 messages, 228 source links) was canonically replanned,
then reconstructed in alternating pairs: one warmup, five measured pairs,
old vs experimental index, with route plan outside the measured interval.
The median construction time was 684.354 -> 46.193 ms; source normalization
calls were 102 -> 6 in every pair. Each candidate passed structural
verification and exact semantic stream/FTS equality with the old
reconstruction. The production-source candidate independently reproduced
the six calls and exact equality. This is a targeted lineage-rich family,
not a representative estimate of full-corpus or end-to-end ingest speed.
For a larger selected two-family group of 36 artifacts, the old replay did
not finish within the bounded experiment; the indexed prototype completed
in 4.563 s and the implementation in 4.215 s, both with 90 normalizations
and matching each other. No old-oracle parity or speedup ratio is claimed
for that larger group. The source archive itself was not changed.

Five focused synthetic fault/edge tests complement the real benchmark:
per-call normalization count with independent replay, conflicting lineage,
source read failure, wrong content address, and equal projected text with
different message IDs/source digests. The existing complete audit remains
required; no Dreaming checkpoint, source authority, or deployment change.
