# Experiment 078 — paired lexical / semantic evidence-quality diagnostic

Issue: #390. This experiment resumes retrieval research after the accepted #500 agent-facing semantic pilot without changing production behavior.

## Question

On a frozen source-linked panel, what candidate-evidence gain or loss does the accepted USER2 512/32 MaxSim route show relative to lexical retrieval?

This is **not** independent relevance adjudication. The target is the immediately observed assistant reply following a bounded technical user question in the accepted source. It is a reproducible source-linked proxy, not a human relevance label.

## Frozen panel

Selection was completed before any ranking/search calls:

- semantic roster: 108 distinct texts from the accepted bounded pilot projection;
- exact source SHA parity: 108/108;
- 14 eligible natural question -> immediate reply pairs under the preregistered rules;
- all 14 eligible queries were RU; the EN stratum remained honestly empty;
- deterministic SHA-order selection produced 6 RU pairs;
- 3 targets have USER2 token count <=512 and 3 have >512;
- no score-dependent refill, no corpus expansion, and no production mutation.

Exact query/target text, message/session identities, frozen pair digests, vectors, request refs and feedback refs remain owner-private and are not committed.

## Two comparisons, deliberately separated

### 1. Matched-roster comparison

All arms rank the same frozen 108-document source roster.

- `bm25_or`: SQLite FTS5/BM25 with the existing `fts_query(..., operator="OR")` primitive used in experiments 053/054.
- `bm25_and`: the matching AND reference.
- `lexical_strict`: current `session_search.search_corpus` strict behavior on the same frozen corpus.
- `lexical_recall`: current `search_corpus(..., recall=True)` behavior on the same frozen corpus.
- `semantic_maxsim`: accepted USER2 512/32 representation and exact generation-filtered MaxSim Qdrant search, with winning matrix/window verification.

The harness fails closed unless the complete searchable lexical text set equals the frozen semantic manifest exactly; having the 108 expected texts plus any extra searchable text is rejected before ranking.

Depth is 10. Metrics are target containment at Top1/3/5/10, MRR@10, returned source-text bytes and per-arm wall time. The latency figures are local/direct operator measurements, not App or end-user latency.

| matched arm | Top1 | Top3 | Top5 | Top10 | MRR@10 | median latency |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 AND | 0/6 | 0/6 | 0/6 | 0/6 | 0.000 | 8.92 ms |
| BM25 OR | 0/6 | 3/6 | 3/6 | 4/6 | 0.215 | 9.42 ms |
| lexical strict | 0/6 | 0/6 | 0/6 | 0/6 | 0.000 | 1.31 ms |
| lexical recall | 0/6 | 0/6 | 3/6 | 4/6 | 0.119 | 3.85 ms |
| semantic MaxSim | 0/6 | 3/6 | 3/6 | **6/6** | **0.292** | 196.24 ms |

Target-rank pairwise comparison at depth 10:

- semantic vs BM25 AND: 6 semantic gains, 0 losses;
- semantic vs BM25 OR: 5 gains, 1 loss;
- semantic vs lexical strict: 6 gains, 0 losses;
- semantic vs lexical recall: 5 gains, 1 loss.

All arms have 0/6 Top1. The result therefore supports semantic **candidate retrieval** on this panel; it does not support semantic adjudication or automatic promotion to a default.

### Target-length diagnostic

For the three <=512-token targets:

- BM25 OR: 3/3 Top10, MRR@10 0.319;
- lexical recall: 3/3 Top10, MRR@10 0.170;
- semantic MaxSim: 3/3 Top10, MRR@10 0.325.

For the three >512-token targets:

- BM25 OR: 1/3 Top10, MRR@10 0.111;
- lexical recall: 1/3 Top10, MRR@10 0.067;
- semantic MaxSim: 3/3 Top10, MRR@10 0.259.

Only one of the three long targets had a semantic winning window beginning after token offset zero (`start=473`). Therefore the observed long-target advantage cannot be attributed solely to recovering evidence beyond the first window; full-window coverage is demonstrated directly in one case, while the other two gains may reflect semantic ranking within the first window.

### 2. Ecological App-backed host comparison

The same six frozen query/target pairs were sent through the current production App-backed Session Search surface using `strict`, `auto`, and opt-in `semantic`. This is intentionally **not** a matched-corpus algorithm comparison: live lexical modes see the federated lexical catalog, while semantic explicitly reports `PARTIAL_PROJECTION` over the accepted 108-document projection.

| host mode | Top1 | Top3 | Top5 | Top10 | MRR@10 | median host wall time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| strict | 0/6 | 0/6 | 0/6 | 0/6 | 0.000 | 4198 ms |
| auto | 0/6 | 0/6 | 0/6 | 0/6 | 0.000 | 3772 ms |
| semantic | 0/6 | 3/6 | 3/6 | **6/6** | **0.292** | 4678 ms |

Host semantic target ranks matched the direct matched-roster MaxSim target ranks **6/6**. Host strict target ranks matched local strict **6/6**. This is strong evidence that the accepted semantic serving path preserves the measured candidate ranking for this bounded panel.

Do not compare the host and direct latency figures as if their difference belonged to one component. The App-backed path includes ChatGPT/App, Arcade, router, request journal, source hydration and other serving overhead in addition to embedding/Qdrant work.

## Auto-policy observation

All six App-backed `auto` calls returned `FOUND` with:

- `strict_group_count=1`;
- `effective_mode=strict`;
- no unavailable lexical shards.

Therefore `auto` never exercised recall. The frozen source-linked target was absent from that one strict group in all six cases, while matched-roster lexical recall contained the target in 4/6 cases.

This is a **policy diagnostic**, not a relevance verdict on the strict result. The current auto rule escalates only after a clean strict `NO_SIGNAL`; this panel demonstrates that a non-target strict `FOUND` can prevent a broader retrieval arm from running. A later experiment may test guarded fallback signals, but experiment 078 does not change serving policy.

## Semantic host receipt and feedback

For all six scored semantic host requests:

- terminal status `FOUND`;
- `coverage=PARTIAL_PROJECTION`;
- `indexed_distinct=108`;
- two accepted semantic source shards;
- `candidate_count=10`;
- `output_truncated=false`;
- mandatory `semantic_pilot_assessment/v1` was written with truthful `outcome=unknown`, `failure_class=unknown`, `usefulness: unknown` and read back by exact feedback reference.

A first orchestration attempt hit the ChatGPT orchestration call-count limit after four additional semantic requests had already completed. Their metrics were not retained and are **excluded from scoring**. Postcondition-first accounting showed all four were feedback-assessed, so they remain visible only in pilot accounting rather than being silently erased or reconstructed.

Final live semantic journal after experiment 078:

- total requests: 18;
- pending: 0;
- failed: 2;
- feedback-eligible terminal requests: 16;
- assessed: 14;
- missing: 2.

Relative to the pre-078 accepted checkpoint, experiment 078 added 10 eligible semantic requests (4 unscored orchestration calls + 6 scored calls), 10 assessments and **zero new missing feedback**. The two missing assessments predate this experiment.

## Disposition

Experiment 078 supports these bounded conclusions:

1. On the frozen six-case source-linked proxy panel, semantic MaxSim improves Top10 target containment over the tested lexical arms and reaches 6/6, but no arm achieves a Top1 target hit.
2. The semantic advantage is strongest on the three long targets (3/3 Top10 vs 1/3 for BM25 OR and lexical recall), but only one long semantic target wins on a later 512/32 window.
3. The production semantic path preserves direct MaxSim target rank on all six cases while honestly remaining `PARTIAL_PROJECTION`.
4. Current `auto` did not broaden retrieval because every query had a strict `FOUND`; this is a concrete trigger-policy research question, not evidence that strict results are irrelevant.
5. Lexical retrieval remains an independent route. No default, hybrid policy, production configuration, index, App, Gateway, credential or service changes are authorized by this result.

A higher-value next experiment should use an independent, larger judged panel with both cases where strict evidence is sufficient and cases where broader retrieval is needed. It can then evaluate deterministic guarded fallback signals before considering any hybrid serving-policy change.
