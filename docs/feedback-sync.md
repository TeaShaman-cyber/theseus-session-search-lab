# Agent feedback — two independent stores (issue #232)

**Current decision, 2026-11-08:** feedback is lightweight operational evidence,
not accepted corpus authority. Keep two feedback stores independent and review
them manually. No automated server-to-Neon synchronization, scheduler or
new JWT/auth service is needed.

## Private App readback checkpoint — 2026-11-19 (issue #272)

This project currently uses **one private App-backed Session Search consumer**,
not a public multi-tenant product. The existing `ssrouter2` deployment **#13**
and Arcade Gateway were independently verified with four tools:
`session_search`, `session_browse`, `session_feedback` and
`session_feedback_get`. A ChatGPT App-hosted exact-ref `session_feedback_get`
returned `FOUND` on three genuine records written in earlier chats. Database
and returned metadata matched; the read span was correlated to the original
search trace in Grafana Tempo using `feedback_ref` and `request_ref`.

At that checkpoint `session_feedback_get` intentionally returned
`notes_present` but **not** the stored `notes` text. Under the follow-up in
#272, the **Git source candidate** additionally returns the original nullable
`notes` (validated 1–4000 chars when present) for an exact 32-hex feedback ref
on the **same private authenticated App route**. Other feedback fields,
`notes_present`, immutable stored records, idempotent writes and existing
permissions remain unchanged. No list/export endpoint or ranking adaptation is
added. Never copy private notes, raw queries or source text into telemetry,
metric labels, logs or public issue receipts.

Source QA and a committed change are not evidence of production rollout. For
each subsequent promotion, verify the active Neon deployment, the unchanged
four-tool Gateway, current host discovery, a real read of a preexisting
record and installed App skill/source parity. Preserve the existing private
`.app.json` binding and historical dated checkpoints below.

## Stores and failure boundary

**Server-side agent:** existing private local feedback inbox, stored near the
agent runtime. The single real feedback-record.v0 already present stays there.
Loss of an ephemeral runtime may lose feedback; for now we accept this risk.

**ChatGPT App:** existing App-backed Session Search router conditionally exposes
session_feedback alongside session_search. The writer stores immutable
feedback-record.v0 only in dedicated Neon PostgreSQL database feedback_issue232
in project theseus-ss-feedback-issue232. It never writes to corpus shard or
production router tables. These stores use the same portable record schema,
but their state is not replicated.

## Manual processing

For an authorized feedback review, collect records independently from the
server's local inbox and the App's feedback_issue232 database using existing
read permissions. Preserve the source of each record, feedback_ref and
received_at; reconcile conflicts with evidence, never by silent overwrite.
Process the selected private combined set with the existing deterministic
feedback_refresh and retrieval_experience code. Findings are reviewed manually,
not automatically promoted into search policy.

The older JSONL exchange and feedback_neon two-way adapter remain in Git
but are not part of the active design. Do not schedule them or automatically
copy records between the server and App.

## App writer contract and implementation status

The existing router accepts POST /mcp with its existing bearer authentication.
The bounded session_feedback input is: baseline_request_ref, optional
result_request_ref, failure_class, operator name/version, outcome and optional
notes. Raw query or target fields are rejected. It derives exactly the same
feedback_ref as the local record contract and stores a UTC received_at.
An exact replay returns UNCHANGED; a conflicting stored record fails.
No UPDATE/DELETE and no raw feedback or SQL error logging.

A separate router environment setting SESSION_SEARCH_FEEDBACK_DATABASE_URL
enables this writer only when it names the exact database feedback_issue232.
The corpus search route remains unchanged; absent this setting the App
continues to expose only session_search.

Neon resource state independently observed:
- project: theseus-ss-feedback-issue232 / plain-voice-04214202;
- branch: main / br-dry-feather-bc0z04nc;
- database: feedback_issue232; table: session_feedback.records_v0;
- limited existing role: feedback_sync_issue232 (legacy setup name),
  SELECT/INSERT true and UPDATE/DELETE false;
- initial record count: zero.

The database/schema and code are separate from production activation. The
existing router is in a different Neon organization than the new database,
so a writer connection setting must be applied through an authorized route
that preserves all existing router deployment environment variables.
Do not pass credentials via chat, Git or issues, or overwrite production
router auth/catalog settings. A green CI test does NOT mean the App write tool
is live. Require a real App tool listing and successful feedback write/readback
before claiming it.

## Semantic pilot single-use assessment (source candidate, #500)

Reuse the v0 writer and append-only store. Every completed opt-in semantic
request requires one truthful agent assessment, including unhelpful and
unknown outcomes. A continuation page of the same captured retrieval is not
a separate request. A failed operation without a request reference is an
operational failure, not a fabricated assessment.

For this single-use assessment only, use the existing fields as follows:

| Field | Value |
| --- | --- |
| `baseline_request_ref` | Actual semantic request reference being assessed |
| `result_request_ref` | Omit (no invented comparison) |
| `operator` | `{ "name": "semantic_pilot_assessment", "version": "v1" }` |
| `outcome` | `unknown` (comparative improvement was not established) |
| `failure_class` | `none`, `low_relevance`, `incomplete_coverage`, `no_signal`, `latency`, `other`, or `unknown` |
| `notes` | Exactly `usefulness: useful`, `usefulness: unhelpful`, or `usefulness: unknown` |

The reserved operator is validated by both JS and Python; arbitrary notes
and invented comparative outcomes are refused. No schema migration, free
text, new feedback store, or automatic ranking change is needed. The v0
reference hash and exact-replay behavior remain unchanged. Single-use
assessments are explicitly ineligible for comparative pattern aggregation.

`semantic_pilot_feedback.audit_completion` accepts a separately established
unique eligible semantic request roster and verified feedback records from
the intended store. It reports distinct assessed and missing requests,
conflicting assessments, exact duplicate records, outside-roster records,
and unambiguous usefulness/failure counts. Conflicts count as submitted but
not unambiguous; empty denominator yields null. It returns aggregates only.
This function cannot establish live cohort completeness or actual delivery.
Pilot activation still requires a durable, privacy-preserving request roster,
real feedback writer/readback correlation, measured overhead, consumer skill
and serving-path verification. Do not equate feedback with ground truth.
This source candidate is not yet a production or installed-skill claim.

## Semantic pilot request accounting (source candidate #500)

The pilot uses a separate minimal table in the **existing dedicated feedback
DB**, not another service or a transcript replica. Migration
`014_semantic_pilot_accounting.sql` defines request reference, admission and
terminal timestamps, and a closed state set. No query, source content,
embedding, provider identity, arbitrary diagnostics, or user profile is stored.
No deployment or role grant is implied by adding the migration to source.

The HTTP MCP handler exposes semantic mode only with the explicit backend,
feedback writer and request journal. It verifies `ADMITTED` before executing
the backend, validates the result and commits/readbacks its terminal state
before returning success. `FOUND`, `NO_SIGNAL`, `TRUNCATED` are feedback-eligible;
`FAILED` and unresolved `ADMITTED` are separate operational outcomes. An
existing request identity cannot admit another dispatch. A terminal transition
is immutable through the journal adapter; exact replay is accepted, conflicts
refused. Storage/validation failure prevents semantic success only; the
existing lexical route and feedback remain independent. Two journal steps
have a provisional configurable wait of 5 seconds each, no automatic retry;
a timed-out SQL operation may still commit. Never claim database cancellation.

Router startup now composes these components through the existing dedicated
feedback connection. `SESSION_SEARCH_SEMANTIC_ENABLED=true` explicitly enables
the candidate, with `SESSION_SEARCH_SEMANTIC_ENDPOINT` and
`SESSION_SEARCH_SEMANTIC_TOKEN` supplied by the approved runtime. Unset/false
preserves the current lexical service. Configurable pilot parameters are
`SESSION_SEARCH_SEMANTIC_MAX_RESULTS`, `SESSION_SEARCH_SEMANTIC_MAX_QUERY_CHARS`,
`SESSION_SEARCH_SEMANTIC_TIMEOUT_MS`, and
`SESSION_SEARCH_SEMANTIC_JOURNAL_TIMEOUT_MS`. Invalid enabled config fails
startup rather than silently advertising an unconfigured service. This does
not install credentials, a listening backend, or a database migration.
Corpus migrations continue to exclude feedback-only 010 and 014.

The denominator is **committed eligible results**, not proof of network delivery
or an agent reading the reply. A committed result whose reply is lost may have
no feedback; keep it in the denominator rather than falsely reporting complete
delivery. Report failed and pending admissions separately. Cohort selection,
readback/export limits, retention and measured additional DB latency still
require serving qualification. Existing Python completion audit verifies actual
v0 feedback records independently. No feedback row is invented for errors.
The migration is exercised in the existing disposable PostgreSQL QA route;
source acceptance alone does not establish installed schema or deployed mode.

## Historical router and Arcade activation acceptance — 2026-11-08

Native Neon deployed the source from exact main commit e9c5b23 to the
existing personal-org ssrouter2 Function with unchanged URI: active
deployment #9 COMPLETED. The original seven env key names were
preserved, and SESSION_SEARCH_FEEDBACK_DATABASE_URL was added,
pointing to the separate issue232 database through its restricted role.
The Arcade control plane added one discovered tool to the existing
Session Search gateway, which reports two exact tools:
TheseusSessionSearch.session_search and TheseusSessionSearch.session_feedback.

Fresh ChatGPT host discovery now selects both tools. A real
session_search request returned FOUND with all four expected shards,
unavailable_shards=[] and request_ref
72849be85a484a83869fa2e263e824c5. That retrieval was genuinely
low-relevance for the current issue-232 activation context, so the App
submitted truthful operational feedback through session_feedback rather
than a disposable synthetic record. The tool returned RECORDED with
feedback_ref 0a3b47e20852d6d45763e1d0e2dec60f.

Independent read-only Neon verification against project
plain-voice-04214202, branch br-dry-feather-bc0z04nc, database
feedback_issue232 found exactly one row with that feedback_ref in
session_feedback.records_v0. The record is retained as genuine retrieval
feedback. This verifies the ChatGPT host -> existing Arcade gateway ->
existing router -> dedicated Neon database write path end to end.

Current checkpoint: LIVE_APP_FEEDBACK_VERIFIED /
NEON_READBACK_VERIFIED / SEARCH_PASS / TWO_INDEPENDENT_STORES /
NO_AUTOMATIC_SYNC.
Server-local storage remains unchanged. No synchronization is scheduled.

The write/readback above is the #232 acceptance checkpoint. After the #264 grouped-default rollout, the production router advanced to deployment #10. Fresh 2026-11-10 Arcade discovery still exposed both `TheseusSessionSearch.session_search` and `TheseusSessionSearch.session_feedback`. No new feedback write was performed for that docs-currentness probe, so the #10 checkpoint proves tool discovery/availability, not a second end-to-end feedback write.

New Neon resource naming and cleanup rules are in docs/neon-housekeeping.md.
