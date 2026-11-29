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
