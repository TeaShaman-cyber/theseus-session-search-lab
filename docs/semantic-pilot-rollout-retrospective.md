# Semantic pilot rollout retrospective (#390 / #500)

This document records reusable lessons from the first agent-facing semantic Session Search pilot. It is a dated engineering/research checkpoint, not a permanent claim about provider topology, deployment IDs, latency, or corpus coverage.

## Why this exists

The semantic research itself advanced substantially before the consumer pilot: multilingual dense retrieval, full-window 512/32 representation, long-document streaming, exact grouped ranking, MaxSim matrix verification, live Qdrant qualification, MCP loopback/live integration, continuation/paging research, and bounded real-corpus diagnostics were already exercised under #390 and related issues.

The final delay in #500 was mostly **serving integration**, not retrieval science. The difficult layers were credential binding, Neon runtime reload semantics, Arcade tool refresh, App/plugin release state, ChatGPT skill-loader state, and host-level acceptance. Future research should not inherit those costs unless it actually changes one of those serving layers.

## Core separation: science is not rollout

Track these states independently:

```text
research question
  -> experiment preregistration
  -> reproducible result / receipt
  -> scientific disposition

operator implementation
  -> source / index / transport qualification
  -> deployment candidate

production serving
  -> runtime deployment
  -> Arcade discovery refresh
  -> App/plugin release
  -> installed-skill readback
  -> real host execution + postcondition
```

A result can be scientifically useful while production is unavailable. A production route can be healthy while a retrieval hypothesis remains unproven. Do not collapse either direction.

For #390, **continue experiments on frozen/local/private research surfaces by default**. Re-enter production rollout only when the experiment needs a new consumer schema, representation, backend contract, credential, resource class, or routing behavior.

## Research lessons preserved from the pre-rollout work

1. **Keep lexical as an independent arm.** Dense/semantic retrieval is candidate evidence, not authority and not a replacement for exact anchors. Literal BM25 remained extremely strong on exact known-item excerpts in experiment 054.
2. **Head-only truncation loses real interior evidence.** Complete 512/32 windows recovered omitted suffix targets that head512 missed. This justified the full-window representation work.
3. **512/32 is a balanced development candidate, not a universal winner.** 256/32 can improve some fine-grained ranks but costs more vectors and lost natural-proxy Top1 cases; 1024/64 reduces vector count but can lose rank quality.
4. **MaxSim is retrieval, not adjudication.** Synthetic boundary work showed high Top3 containment but only moderate unambiguous Top1. Ranking quality still needs source-linked natural evaluation.
5. **Continuation matters.** Fixed-roster paging can expose useful evidence beyond Top5 without reranking or re-encoding. Captured-roster exhaustion is not historical completeness.
6. **Long documents must fail explicitly or stream completely.** The retained projection contained a 170-window text. Silent clipping is forbidden.
7. **Projection coverage must stay explicit.** The first production semantic pilot is `PARTIAL_PROJECTION`; it must not be described as complete Session Search history.
8. **Feedback is part of the experiment.** A successful semantic request with `request_ref` creates a feedback obligation even when the result is unhelpful or NO_SIGNAL.

## Infrastructure lessons from #500

### 1. Preserve stable consumer identity

The correct production move was **not** to create a second router/App/Gateway/tool. The accepted path kept:

- the existing App-backed Session Search plugin;
- the canonical Arcade remote server `theseus-session-search`;
- the existing Gateway;
- the stable qualified tool identity `TheseusSessionSearch.session_search`.

New capability was added in place by changing the existing backend/runtime and refreshing discovery.

**Rule:** candidate servers may exist for isolated diagnostics, but production promotion preserves the existing consumer identity unless a separate architecture decision explicitly says otherwise.

### 2. Deployment completion is not runtime reload evidence

A completed deployment is only a control-plane fact. Module-scope configuration or a loaded runtime may still expose stale behavior.

**Rule:** after source/config/env changes, verify the actual serving postcondition. When the runtime requires it, create a fresh deployment on the same URI, then re-read health/schema rather than inferring reload from `completed`.

### 3. Source, deployed runtime, Arcade discovery, plugin release, and skill-loader are separate states

The pilot exposed several distinct copies of truth:

```text
Git source
  != deployed router runtime
  != Arcade discovered tool schema
  != plugin release contents
  != installed skill-loader snapshot in an already-open chat
```

The final skill update proved this directly: plugin release 1.0.13 contained the new semantic skill while the already-open chat still held the older skill snapshot until the existing App was explicitly invoked again.

**Rule:** verify each boundary that matters to the claim. Do not infer installed plugin/skill state from a merged commit or Plugin Creator mutation alone.

### 4. Postcondition-first after ambiguous mutations

The Arcade refresh POST succeeded server-side while the SDK failed parsing the response. Retrying would have been unnecessary and potentially confusing.

**Rule:** after timeout, client parse error, or ambiguous mutation response, inspect the target postcondition before retrying. Executor/client failure is not proof the target mutation failed.

### 5. Credentials belong to runtime boundaries, not chat or command arguments

The final production semantic binding reused existing scoped credentials from GNOME Secret Service and staged them only in user tmpfs for the Neon deployment step. Secret values were never copied into chat, Git, issue comments, or CLI arguments.

**Rule:** prefer provider-held integration, keyring, or tmpfs-backed operator mechanics. Keep secret names distinct from secret values in receipts.

### 6. Human review is a valid first-class operator surface

When the direct exe.dev MCP path could not perform the credential-sensitive operation, installing Remote Desktop Commander on the same governed VM provided a reviewable `Run / Cancel` surface. The operation remained on the same machine and authority domain; only the human-approval transport changed.

**Rule:** a review panel is a human-in-the-loop execution surface, not a bypass. Preserve exact operation intent and inspect the target postcondition afterwards.

### 7. Host safety refusals are routing evidence, not scientific evidence

A blocked assistant-side helper creation did not mean the semantic design or Neon configuration was wrong. It meant that execution route was unavailable under the host policy.

**Rule:** do not redesign retrieval science merely to make a host safety filter green. Respect the refusal, preserve state, and continue only through independently permitted routes.

### 8. Full backfill and pilot acceptance are independent

The 108-document qualified semantic projection was sufficient for a bounded agent-facing pilot. Waiting for the full retained projection would have turned a rollout validation into an unrelated scale prerequisite.

**Rule:** state the projection explicitly and accept/reject the pilot against its preregistered scope. Scale work remains separate.

### 9. Tool discovery is the runtime contract

Git and router source can describe a capability that the current ChatGPT surface has not discovered yet. Conversely, the host can expose a refreshed schema after a control-plane operation even when a client reports an error.

**Rule:** agent-facing acceptance requires fresh `Arcade_SelectTools` discovery and a real `Arcade_UseTool` call. Do not infer host capability from source alone.

### 10. Feedback accounting needs a denominator

Mandatory feedback is only observable if eligible semantic requests are journaled independently of feedback rows. The live pilot therefore keeps the semantic request roster separate from feedback records.

**Rule:** report `eligible`, `assessed`, `missing`, `failed`, and `pending`; never normalize incomplete feedback to 100%. Missing feedback is experiment data.

## Reusable rollout sequence

Use this only when a future experiment actually needs a production change.

1. Freeze the accepted research/operator source revision and representation identity.
2. Qualify backend behavior independently of ChatGPT/App integration.
3. Deploy to the **existing** production router identity/URI where architecture requires stable identity.
4. Verify runtime postcondition directly; deployment status alone is insufficient.
5. Bind credentials through governed runtime storage; never paste values into chat, Git, logs, or command arguments.
6. Refresh the existing Arcade worker discovery.
7. Verify postcondition before retrying any ambiguous refresh/update response.
8. Update the existing App-backed plugin with a guarded current-release mutation; preserve `.app.json` and App identity.
9. Read back plugin release contents.
10. Explicitly invoke/select the existing App if the current chat still carries a stale skill-loader snapshot, then read the installed skill again.
11. Freshly discover all expected tools and the exact `session_search` schema.
12. Run bounded lexical health controls.
13. Run the bounded semantic request and preserve `request_ref`, `PARTIAL_PROJECTION`, `indexed_distinct`, and `source_shards`.
14. Record mandatory semantic feedback and exact `feedback_get` readback.
15. Read the live request/feedback denominator and report incompleteness honestly.
16. Persist one terminal acceptance receipt in the covering Issue.

## Failure isolation map

Classify failures at the smallest observed layer:

```text
research fixture / benchmark
representation / encoder
index / Qdrant
source readback
semantic operator
transport
router runtime
Neon deployment
Arcade worker discovery
Gateway allowlist
App/plugin release
skill loader
ChatGPT host invocation
feedback writer/readback
```

A failure in one layer is evidence about that layer only. Avoid global diagnoses such as “semantic search is broken” when only App discovery is stale.

## What does not need to happen for the next #390 experiment

Unless a new hypothesis specifically requires it, the next experiment does **not** need:

- another Neon deployment;
- another Arcade worker/Gateway mutation;
- another plugin release;
- new credentials;
- a new App or MCP identity;
- a completed full-corpus backfill;
- a new persistent service.

The accepted production pilot can remain a measurement surface while research continues independently.

## Next research direction after #500

The highest-value next step is a **paired lexical/semantic evidence-quality experiment** on a frozen private query/target panel, using the already accepted production semantic route only as one measured arm rather than as infrastructure to redesign.

The experiment should compare at least:

- strict lexical;
- auto lexical (`strict -> recall` only after a clean strict miss);
- semantic MaxSim pilot;
- optional literal/BM25 reference where the frozen target permits it.

Measure target evidence hit at bounded depths, rank, returned source bytes/groups, latency, semantic winning-window provenance, and explicit useful/unhelpful feedback. Keep absent controls and wrong-revision/confusable distractors. Freeze target message/source identities before running scores. Keep private query/text material off Git; publish only aggregate receipts and non-sensitive identities already authorized for research.

Do not change production behavior as part of the measurement. A later hybrid/reranking decision should be based on the paired result, not on the fact that semantic serving now exists.

## Dated checkpoint

The first agent-facing semantic pilot was accepted and #500 closed on 2026-12-05. The accepted host surface exposed five Session Search tools and `search_mode = strict|recall|auto|semantic`; semantic results explicitly reported `PARTIAL_PROJECTION` and mandatory feedback round-trip. These facts are dated runtime evidence, not permanent topology or SLA constants.
