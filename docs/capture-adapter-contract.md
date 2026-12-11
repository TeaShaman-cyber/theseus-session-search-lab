# Capture adapter contract

A capture adapter turns a session-history source into an artifact the importer can validate and normalize.

## Required properties

1. Stable artifact boundary.
2. Explicit format/schema identifier when available.
3. Integrity metadata sufficient to detect corruption or partial writes.
4. Session/message ordering or timestamps.
5. Coverage metadata when the source can be partial or paginated.
6. No claim that a missing message means the event never happened unless coverage is independently complete.


## Portable authority matrix

The portable boundary is provider-neutral and representation-agnostic. A ZIP, JSON document, SQLite database, Markdown file, or transport channel does not become authoritative merely because of its format.

| Layer | Responsibility | Authority boundary |
| --- | --- | --- |
| **Source capture bytes + content hash** | Evidence of the exact bytes presented to an adapter/importer | Authoritative for that captured artifact only; not proof of complete platform history |
| **Versioned schema + adapter interpretation** | Defines how provider/source bytes map to stable session identity, message identity, ordering, coverage, roles, and provenance | Authoritative only for the normalization semantics encoded by that schema/adapter version |
| **Capture manifest / transformation receipt** | Integrity, source provenance, coverage observations, recovery/member selection | Authoritative only for claims explicitly verified by that capture/recovery operation |
| **Accepted-artifact ledger** | Durable corpus membership | Authoritative for which immutable artifacts belong to the corpus |
| **Normalized corpus state** | Regeneratable accepted state derived from ledger members + immutable artifacts | Derived state; never historical source authority by itself |
| **Retrieval projection** | FTS/ranking/search convenience | Disposable projection; never authority for whether an event happened |
| **Transport/storage channel** | Byte delivery | Carrier only; successful delivery does not imply parse, acceptance, persistence, or refresh |

The stable non-equivalences are:

```text
capture_present != complete_history
transport_success != artifact_accepted
artifact_accepted != projection_verified
search_miss != historical_absence
message_id_overlap != session_identity
```

A portable artifact therefore needs enough evidence for the adapter to establish integrity, versioned interpretation, stable session identity, ordering, coverage, and source provenance. Acceptance into a corpus is a separate operation with its own durable ledger/receipt. Deterministic rebuild and search projections consume accepted artifacts; they do not upgrade the historical authority of those artifacts.

## Initial Barn Doctor adapter observation

The first development prototype observed `barn-doctor-export:v1` from Barn Doctor `0.2.3`. Its manifest can contain member byte counts and SHA-256 digests, and its optional conversation payload can be direct UTF-8 JSON.

This is an observed adapter format, not the canonical Session Search schema.
## Paginated capture requirements

For a multi-page artifact, the adapter/importer boundary preserves:

- manifest order as capture sequence;
- page start/end cursors when present;
- `has_previous_page` / `has_next_page`;
- message count and time bounds for each payload page;
- message-to-page provenance.

The importer may deduplicate repeated `message_id` values only when the complete message objects are identical. A conflicting duplicate is a hard import failure.

Coverage is explicit:

- `PARTIAL_SESSION_SLICE` when the oldest observed page still reports earlier history;
- `COMPLETE_EXPOSED_CONVERSATION` when the oldest observed page reports `has_previous_page=false`.

`COMPLETE_EXPOSED_CONVERSATION` is scoped to the history exposed by the captured source for that conversation. It does not imply completeness across other chats, deleted history, inaccessible branches, or unobserved provider state.

## Cross-conversation contamination and membership provenance

A capture artifact can contain provider fetches for more than one conversation even when the user-visible workflow appears to be focused on one active chat. Therefore payload membership is an explicit capture concern, not something the importer may infer from proximity.

For adapters that record network request metadata, preserve enough provenance to bind each captured payload to its request and stable provider conversation identity when available. For Barn Doctor-style captures this includes the request key, endpoint class, and `conversationId` associated with captured `conversation_get` / `conversation_messages` bodies.

A complete pagination claim requires both:

1. coverage evidence showing the exposed history boundary was reached; and
2. membership evidence showing every included page belongs to the claimed conversation.

The ordinary Barn Doctor importer still does not retroactively prove membership for legacy pages that lack independently captured request/session provenance. Provenance-aware Barn recovery is implemented by the separate recovery path from Issue #16 and can materialize a derived single-session artifact when request provenance proves ownership. That recovery capability does not strengthen already accepted legacy evidence by itself. A legacy Barn Doctor `COMPLETE_EXPOSED_CONVERSATION` value without proven page membership records an observed pagination boundary only and **must not be used as evidence of absence** for historical claims.

If a portable artifact exposes multiple stable conversation identities, the ordinary importer remains fail-closed with `BLOCKED_MIXED_SESSION_ARTIFACT`. Provenance-aware preprocessing is a separate adapter/recovery layer; see [Mixed capture artifact recovery](mixed-artifact-recovery.md) and Issue #16.


## Official Google My Activity / Gemini Apps adapter

The official Gemini activity adapter consumes only the Gemini Apps product member from a Google Takeout My Activity archive. The currently verified parser contract is the observed Russian `Мои действия/Приложения Gemini` surface. An English `Gemini Apps/MyActivity.html` member is recognized but fails closed as an unsupported locale until its prompt and timestamp shapes are covered by explicit fixtures. AI Mode is treated as a distinct product and is never merged into Gemini chat history by proximity.

For a supported prompt card, the source itself must expose:
- the explicit prompt activity marker;
- exactly one parseable provider activity timestamp;
- prompt text;
- zero or more response text;
- zero, one, or multiple Gemini app IDs from the activity detail links.

Exactly one app ID establishes provider conversation identity. Multiple or missing IDs do not authorize the adapter to guess; those cards are isolated under deterministic unresolved session identity while retaining all observed related IDs.

The account-activity timestamp applies to the observed prompt event. The adapter must not manufacture an assistant response timestamp from that same value. Ordering is preserved separately through a snapshot-independent integer provider-order key derived from prompt second + activity signature + occurrence rank + role. A hash collision between different activity signatures within the same second blocks rather than silently reorders evidence.

Attachment hrefs are provenance, not implicit file authority. Relative references are URL-decoded and resolved only when they map unambiguously to a regular member of the same captured Takeout. Resolved members record exact SHA-256 and byte size. Missing or malformed references remain explicit unresolved attachment references; they do not cause invented attachment content.

Every child binds the exact parent Takeout SHA-256, source My Activity member SHA-256, provider app ID when available, source activity-card lineage, and `OFFICIAL_MY_ACTIVITY_EXPOSED_SNAPSHOT` scope. Coverage remains `PARTIAL_SESSION_SLICE`: an official account export is stronger evidence than a NotebookLM-preserved copy, but it is still a snapshot of exposed provider history and cannot prove that deleted or otherwise unexposed turns never existed.

Reconciliation with NotebookLM rescue evidence is non-destructive. Exact canonical role/content overlap may establish that a rescue session has one best official counterpart, but partial overlap does not authorize ledger mutation, evidence deletion, or silent session routing. Rescue-only content remains accepted secondary evidence.

## NotebookLM-preserved Gemini rescue observation

Google Takeout can preserve Gemini conversations indirectly as NotebookLM source HTML even when the ordinary Gemini product directory contains only non-chat data such as Gems or Scheduled Actions. The rescue adapter treats these HTML sources as **secondary captured evidence**, not as provider-complete Gemini history.

Supported source members are NotebookLM `Sources/*.html` files containing explicit `User` and `Gemini` role markers. The adapter preserves the observed marker order without inventing missing turns, timestamps, provider message IDs, or Gemini conversation IDs. Distinct source paths remain distinct evidence even when their text is identical.

Every child artifact binds:
- exact parent Takeout SHA-256 and byte size;
- exact NotebookLM member path and member SHA-256;
- deterministic synthetic session/message identities derived only from observed bytes/path/order;
- `PARTIAL_SESSION_SLICE` coverage;
- preservation scope `PARTIAL_SECONDARY_COPY`.

This source can improve retrieval continuity but cannot support historical-absence claims. A later official Gemini/My Activity export should be treated as stronger independent evidence and reconciled rather than silently replacing the rescued NotebookLM copies.

## Official ChatGPT account-export adapter

The ChatGPT account-export adapter treats the provider mapping graph as authoritative historical evidence. `parent` links define graph structure; `current_node` is an observed active terminal marker, not branch identity authority. Every terminal leaf is materialized as its own root-to-leaf portable artifact so alternate continuations are never concatenated into fictitious dialogue.

The base semantic session follows the uniquely earliest timestamped child at every fork. Any branch that deviates from that base receives a deterministic path-choice suffix. If a fork lacks enough distinct timestamp evidence to choose the base branch deterministically, ingestion blocks rather than relying on JSON member or mapping order. Missing message timestamps on non-forking paths remain unknown.

Account export ZIPs are snapshots, not proof of complete provider history, so ChatGPT-derived children are conservatively marked `PARTIAL_SESSION_SLICE`. Each child records the adapter version, parent ZIP digest, source conversation identity, source conversations member, selected leaf, observed `current_node`, branch mode, and whether the selected leaf was current in that snapshot. A branched snapshot family is accepted for branch reconciliation only when its declared branch set is complete; a lone child from a multi-branch snapshot does not become branch authority.

When a legacy/raw artifact shares the provider conversation identity of an accepted branched ChatGPT family, source identity and projected branch identity are deliberately separated. Exact `(message_id, canonical_message_sha256)` evidence is intersected across official branches. Evidence common to every branch is non-discriminating; provider-only raw rows absent from all official branches are ignored for routing. A unique branch match becomes derived `BRANCH_MATCH`; contradictory branch-only evidence fails closed; common-only or zero-overlap evidence becomes deterministic `UNRESOLVED` isolation. Multimodal text projections may additionally contribute the cryptographically verified raw-content lineage digest. Accepted artifact bytes and ledger metadata are never rewritten by this routing step.

This routing contract is projection schema `session-search-corpus-v2`. A v1 projection must be rebuilt from accepted evidence before ordinary writes continue. Rebuild/verification derive and compare the routing table alongside sessions, messages, provenance, and FTS; manual SQLite or ledger surgery is not a repair mechanism.

Multimodal user/assistant records are split into a searchable text projection plus an explicit trace retaining the provider multimodal structure and message metadata. Hidden reasoning content remains non-dialogue according to the canonical normalizer. Real account data is private acceptance evidence only; public fixtures must be synthetic.


### Observed assistant answer completion across snapshots

An official export can observe a final-channel assistant message while its generation is still in progress. A later snapshot can expose the same provider message with an extended body. The adapter preserves the provider top-level status, end-turn, channel and recipient in the child metadata for ordinary final assistant text; historical children without those fields have no lifecycle authority by themselves.

The projection may prefer a completed body only when immutable official-child evidence proves all of the following:

- the same projected branch, source conversation, provider message/node identity and creation time, from distinct parent ZIP identities;
- one strictly shorter exact text prefix with explicit in-progress / non-terminal state, and one unambiguous successfully completed final answer with end-turn and completion metadata;
- the same ancestor path and request/turn identity, or a merged-answer continuation with matching explicit request/turn IDs, a strict ancestor-path and source-message-roster extension, and only same-turn hidden assistant continuation nodes in the added path.

Legacy evidence without lifecycle fields can participate only when a rederived child from the exact same verified parent export attests the same canonical body, complete legacy source-object digest (excluding only the newly added lifecycle fields), source identity and ancestor path. Preserve the legacy artifact and ledger entry; do not rewrite it or guess its status. Conflicting explicit states in one parent snapshot, unrelated edits, different completed bodies, arbitrary branch changes and unresolved conflicts still fail closed.

The completion plan is ephemeral and derived before canonical replay. It selects only the searchable row body and canonical digest; the original page/source-object coordinates and every accepted artifact remain unchanged and recoverable. Rebuild and full verification must independently derive the same selection. Single-child imports carrying explicit lifecycle observations that overlap existing identified messages must reconcile the full evidence set before publication, including same-body imports that could invalidate an existing completion. Check overlap under the mutation lock; unrelated single-branch children retain incremental ingestion and final batch verification. Malformed explicit request/turn metadata cannot serve as positive lifecycle evidence and must not hide contradictory snapshot observations. This is not a general message-revision model, a provider signature, or a license to choose the longest answer. The source acquisition and parent ZIP identity must be independently verified by the operator.
