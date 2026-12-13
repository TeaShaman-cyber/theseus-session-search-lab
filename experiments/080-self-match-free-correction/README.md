# Experiment 080 — self-match-free correction of #078/#079

Issue: [#390](https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/390)

**Status: COMPLETE for the preregistered frozen-panel measurement.** Corrected local and semantic arms were run on the unchanged #078/#079 panels. The accepted result is source-linked retrieval-rank evidence only, not an independent relevance judgment, and authorizes no production or fallback-policy change.

## Question and scope

Do the matched-roster target-rank results and local strict-trigger diagnostic from #078/#079 persist when the exact source query text is excluded from every candidate arm?

This is a protocol correction on the original frozen panels, not a new cohort or production-policy experiment. No query/target pair was added, removed, reordered, refilled or resampled. The target remains the source-linked immediately observed assistant reply, not an independent human relevance judgment.

## Frozen sources

- #078: exact six-case `FROZEN_PRE_RANKING` panel and accepted 108-distinct-text source/semantic generation.
- #079: exact 69-case `FROZEN_PRE_RANKING` panel; 637 ChatGPT sessions; 131,411 eligible occurrences; 44,788 distinct texts; semantic generation `8e7aa11d2d1c72866d5a29ae09ed9ff734a07682cff105861aea68ee433d6483`; manifest SHA `8885edb5887984aa7363084e313ef2a81064f42aab0fcea1f4c60672eb3d1356`; accepted source generation `a7c02183683a5e8a72a140b307a24cc10ffce2845674a976fcdb201a1d68c784`.

## Correction protocol

Every case reloads its exact query text from the source row and verifies SHA-256 against the frozen panel's `query_text_sha`. The evaluated unit is the exact-text group/distinct-text roster; exclusion removes the entire exact query-text SHA, including identical-text occurrences. No occurrence-level duplicate is allowed to re-enter as an apparent answer.

Exclusion stage is arm-specific and matches the preregistration:

- **BM25 AND/OR:** remove the query SHA from the frozen distinct-text roster before FTS5 ranking. #078 builds the per-case BM25 roster without that text. #079 removes the matching row from the in-memory FTS5 index during that case's rank operation and restores it afterwards. A focused regression test verifies that delete/rank/restore produces the same ordering as a fresh index built without the query document.
- **Lexical strict/recall:** request 11 groups from the unchanged corpus operator, remove the exact query SHA from the ordered result, then evaluate the first 10 remaining groups. Do not refill from another source.
- **Semantic MaxSim:** same accepted USER2 512/32 encoder and exact Qdrant generation filter; request 11 verified candidates, remove the query SHA, then evaluate the first 10. This was executed for all 6 #078 and 69 #079 frozen cases; exact generation membership was checked before and after each batch.

Preserve the actual post-exclusion candidate count; do not refill or resample. This is text-group-level exclusion, consistent with the preregistered distinct-text candidate unit; it is not a separate occurrence-identity ablation.

```mermaid
flowchart TD
  P[Frozen query / target pair] --> Q[Verify source query SHA]
  Q --> B[BM25: remove query SHA from roster]
  B --> BR[Rank remaining FTS5 corpus]
  Q --> L[Lexical: fetch 11 groups]
  L --> LX[Remove exact query SHA]
  Q --> S[Semantic MaxSim: fetch 11 verified hits]
  S --> SX[Remove exact query SHA]
  BR --> T[Evaluate Top 10]
  LX --> T
  SX --> T
  T --> A[Aggregate by arm and frozen stratum]
```

## Corrected local results — v5

Only the v5 private outputs are current. The earlier local v1/v2/v3/v4 files are retained as historical debugging evidence and are superseded.

### #078 — six frozen RU cases

| arm | Top1 | Top3 | Top5 | Top10 | MRR@10 | median local ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 AND | 0/6 | 0/6 | 0/6 | 0/6 | 0.0000 | 5.43 |
| BM25 OR | 1/6 | 3/6 | 3/6 | 4/6 | 0.3611 | 5.85 |
| lexical strict | 0/6 | 0/6 | 0/6 | 0/6 | 0.0000 | 0.83 |
| lexical recall | 0/6 | 0/6 | 3/6 | 4/6 | 0.1458 | 3.58 |

By frozen target-length stratum:

| stratum | arm | Top1 | Top3 | Top5 | Top10 | MRR@10 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| RU/short n=3 | BM25 OR | 1 | 2 | 2 | 3 | 0.5556 |
| RU/short n=3 | lexical recall | 0 | 0 | 2 | 3 | 0.2083 |
| RU/short n=3 | strict / BM25 AND | 0 | 0 | 0 | 0 | 0.0000 |
| RU/long n=3 | BM25 OR | 0 | 1 | 1 | 1 | 0.1667 |
| RU/long n=3 | lexical recall | 0 | 0 | 1 | 1 | 0.0833 |
| RU/long n=3 | strict / BM25 AND | 0 | 0 | 0 | 0 | 0.0000 |

BM25 excluded the query SHA before ranking in all six cases. Each lexical arm contained the query SHA in its 11 prefetched groups in all six cases and removed it before Top-10 scoring. After exclusion, strict returned zero groups in all six cases; recall and BM25 OR returned 10 in all six; BM25 AND returned zero.

Against the original #078 private per-case result, corrected target rank improved in 4/6 cases for BM25 OR and 4/6 for lexical recall; neither worsened. BM25 AND and strict target ranks were unchanged in all six cases.

### #079 — 69 frozen RU/EN × short/long cases

| arm | Top1 | Top3 | Top5 | Top10 | MRR@10 | median local ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 OR | 3/69 | 8/69 | 11/69 | 14/69 | 0.0911 | 49.40 |
| lexical strict | 0/69 | 1/69 | 1/69 | 1/69 | 0.0072 | 11.10 |
| lexical recall | 0/69 | 2/69 | 3/69 | 8/69 | 0.0266 | 1129.10 |

By frozen language/target-length stratum:

| stratum | arm | Top1 | Top3 | Top5 | Top10 | MRR@10 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| RU/short n=24 | BM25 OR | 1 | 4 | 4 | 6 | 0.1076 |
| RU/short n=24 | lexical recall | 0 | 1 | 1 | 3 | 0.0292 |
| RU/short n=24 | strict | 0 | 0 | 0 | 0 | 0.0000 |
| RU/long n=24 | BM25 OR | 2 | 4 | 7 | 8 | 0.1542 |
| RU/long n=24 | lexical recall | 0 | 1 | 2 | 5 | 0.0473 |
| RU/long n=24 | strict | 0 | 1 | 1 | 1 | 0.0208 |
| EN/short n=18 | all three local arms | 0 | 0 | 0 | 0 | 0.0000 |
| EN/long n=3 | all three local arms | 0 | 0 | 0 | 0 | 0.0000 |

BM25 excluded the query SHA from the FTS5 roster before ranking in all 69 cases. Each lexical arm contained the query SHA in its 11 prefetched groups in all 69 cases and removed it before Top-10 scoring.

After exclusion, strict returned 0 groups in 66 cases, 1 group in one case and 2 groups in two cases. It missed the frozen target in 68/69 cases; two nonempty strict results still lacked the target. Lexical recall recovered the target in 7 of those 68 strict-target-miss cases. Recall returned 10 groups in 41 cases and fewer than 10 in the other 28; no refill was performed.

Against the original #079 private per-case result, corrected target rank improved in 13/69 cases for BM25 OR, 8/69 for lexical recall and 1/69 for strict; no case worsened for these local arms. The number of Top-10 target hits stayed at 14/69 for BM25 OR, increased from 6/69 to 8/69 for recall, and stayed at 1/69 for strict. BM25 OR MRR rose from 0.0566 to 0.0911. These are paired rank changes on the same 69 cases, not a new sample.

## Corrected semantic results — v1

The same frozen panels were rerun with the accepted USER2 query encoder and exact Qdrant generation. No case was added, removed, reordered, refilled or resampled. For every semantic case, the runner fetched 11 verified groups, removed the exact query-text SHA, and evaluated the remaining 10.

### #078 — six frozen RU cases

| arm | Top1 | Top3 | Top5 | Top10 | MRR@10 | median ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 AND | 0/6 | 0/6 | 0/6 | 0/6 | 0.0000 | 10.22 |
| BM25 OR | 1/6 | 3/6 | 3/6 | 4/6 | 0.3611 | 11.78 |
| lexical strict | 0/6 | 0/6 | 0/6 | 0/6 | 0.0000 | 1.71 |
| lexical recall | 0/6 | 0/6 | 3/6 | 4/6 | 0.1458 | 5.11 |
| semantic MaxSim | 2/6 | 3/6 | 4/6 | **6/6** | **0.4986** | 221.71 |

This is a six-case panel; its 6/6 semantic Top-10 result is descriptive, not a generalization claim.

### #079 — 69 frozen RU/EN × short/long cases

| arm | Top1 | Top3 | Top5 | Top10 | MRR@10 | median ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 OR | 3/69 | 8/69 | 11/69 | 14/69 | 0.0911 | 54.70 |
| lexical strict | 0/69 | 1/69 | 1/69 | 1/69 | 0.0072 | 12.53 |
| lexical recall | 0/69 | 2/69 | 3/69 | 8/69 | 0.0266 | 1189.93 |
| semantic MaxSim | 9/69 | 10/69 | 12/69 | **17/69** | **0.1538** | 186.33 |

Semantic MaxSim by frozen stratum:

| stratum | n | Top-10 hits | MRR@10 |
| --- | ---: | ---: | ---: |
| EN/long | 3 | 0 | 0.0000 |
| EN/short | 18 | 2 | 0.0194 |
| RU/long | 24 | 8 | 0.1730 |
| RU/short | 24 | 7 | 0.2546 |

### Paired #079 comparison

The exact paired test is on Top-10 discordance; p-values below are not tests of human relevance.

| comparison | rank gain/loss/tie | Top-10 semantic-only / other-only | exact p | Holm-adjusted p |
| --- | ---: | ---: | ---: | ---: |
| semantic vs BM25 OR | 13 / 7 / 49 | 8 / 5 | 0.5811 | 0.5811 |
| semantic vs lexical recall | 17 / 4 / 48 | 13 / 4 | 0.0490 | 0.0981 |
| semantic vs lexical strict | 17 / 0 / 52 | 16 / 0 | 0.0000305 | 0.0000916 |

Thus MaxSim has 17/69 Top-10 hits versus BM25 OR's 14/69, but the paired difference is not statistically significant (Holm-adjusted p=0.5811). The comparison with lexical recall is also not significant after Holm correction. The strong contrast with strict must be interpreted alongside strict's 66/69 empty results.

### Semantic exclusion and generation verification

- Exact query-text SHA exclusion was applied in **6/6 #078** and **69/69 #079** semantic cases.
- Every semantic arm fetched 11 candidates; the query text was present in the prefetch and removed; exactly 10 remained for Top-10 scoring. No query self-match entered the evaluated Top 10.
- Qdrant postflight and a separate independent membership readback both returned **108/108** for #078 and **44,788/44,788** for #079.
- Private results are mode 0600; independent readback verified both generations, case counts, exclusion fields, and absence of raw query/target text fields:
  - #078: SHA-256 0ed3273eaec8418091e103e2143f8cb1152499a0a8338f1abbdf5b2b8244bd72.
  - #079: SHA-256 079f885a0b2728250fc997d370dd8a2e98421b4ba18286b0a8f5eae430259340.

### Interpretation boundary

- **FACT:** the exact query text was excluded from every semantic arm before Top-10 evaluation; the corrected semantic runs passed exact-generation postflight and independent membership readback.
- **FACT:** #079 semantic MaxSim has 17/69 Top-10 target hits and MRR@10 0.1538; BM25 OR has 14/69 and 0.0911.
- **FACT:** the paired MaxSim-vs-BM25 OR Top-10 difference is not statistically significant (Holm-adjusted p=0.5811). Do not claim a MaxSim winner over BM25 from this panel.
- **FACT:** semantic MaxSim differs strongly from strict, but strict returns zero candidates in 66/69 cases. This does not establish a general evidence-sufficiency advantage.
- **UNKNOWN:** whether these source-linked immediate-reply proxy rankings correspond to independently adjudicated human relevance or answer-bearing sufficiency.
- **WITHDRAWN:** the original #078/#079 inference that nonempty strict FOUND suppressed fallback in a meaningful way. The App-backed observation was confounded by the same source-query-in-corpus construction.

No auto rule, threshold, production router, App, Gateway, Arcade worker, index generation, credential, default or serving policy changed.

## Execution and verification

- Original donor probes remain unchanged; the experiment wrapper applies only the preregistered exclusion stage and fetch-depth adjustment.
- Private v5 result files are atomically written/read back with mode `0600`: #078 SHA-256 `6baa40aac3fb25b4bb48b8392e99930403b284bcfe7432dfcbc55ae7ae267c46`; #079 SHA-256 `5e6870b43c1332ffa73bd576e1fa665186a4aed6399a577fbc70601445d2c4ac`. #079 source projection/generation identity was checked before and after ranking; its final projection remains 44,788 distinct texts / 131,411 occurrences / 637 sessions.
- 21 focused tests pass, including instrumented #078/#079 BM25 pre-ranking exclusion, FTS5 delete/rank/restore equivalence to a fresh excluded index, shared lexical-arm scoring/case serialization, semantic-adapter tests for both donor call forms (11 fetched, exact query SHA excluded before Top-10), and exact Qdrant generation postflight membership checks for #078. The two new BM25 wiring tests were observed failing before the wrapper correction and pass afterwards; the two new membership tests were observed failing before the helper was added and pass afterwards.
- Canonical tools/dev/check: DEV_CHECK_PASS; 264/264 JavaScript tests, bundle build/static check, Python QA, repository contract, App overlay, strict JSONL, Biome and Ruff pass. Full Python unittest discovery: 1,283/1,283 pass, including all 21 Experiment 080 tests. The check used a temporary CPython 3.12 environment populated from the pinned USER2 runtime lock (without PyTorch, because inference remains remote) plus requirements-dev.txt; no repository dependency files changed. SonarCloud initially found 26 duplicated lines in the experiment runner; extracting shared lexical scoring and case-record helpers removed all new-code duplication. Final PR quality gate before this narrow postflight addition: OK, new duplicated lines density 0.0% (threshold 3%). Zizmor remains advisory with 3 unsuppressed findings (2 medium, 1 informational); this is not a clean Zizmor result and those pre-existing workflow findings were not changed by this experiment.
- Corrected semantic execution is complete on both unchanged panels. #078 measured 6 cases on generation 8fff9f2e…; #079 measured 69 cases on generation 8e7aa11d…. The runner verified exact postflight membership; a separate read-only Qdrant membership call independently returned 108 and 44,788 respectively. The private result artifacts were read back independently, verified mode 0600, exact generation/case identity, all semantic query-SHA exclusions, and no raw query/target text fields. Artifact SHA-256 values are recorded above.
- The earlier assistant-host refusal while creating the runner remains UNKNOWN. The private runner was subsequently created and executed on the same VM through the explicitly delegated Remote Desktop Commander surface; this successful execution does not establish why the earlier refusal occurred. The execution runtime was Python 3.12.3 with Transformers 4.57.1 and tokenizers 0.22.1. The existing GNOME Keyring credential was reused; no credential rotation, alternate credential or production mutation occurred.

## Next acceptance step

The preregistered #080 frozen-panel retrieval comparison is complete. It does not establish human relevance, answer-bearing sufficiency, a guarded-fallback threshold or a production-policy change. Any answer-sufficiency study must be separately scoped and independently adjudicated; do not re-run #080 or tune auto from these proxy results. PR #532 remains draft pending the outstanding independent CodeRabbit review and required review gates.
