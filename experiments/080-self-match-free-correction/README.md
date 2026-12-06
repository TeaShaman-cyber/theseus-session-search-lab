# Experiment 080 — self-match-free correction of #078/#079

Issue: [#390](https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/390)

**Status: PARTIAL.** Corrected local BM25 and lexical arms are complete on the exact frozen #078/#079 panels. Semantic MaxSim remains pending; no corrected four-arm comparison or guarded-fallback conclusion is accepted.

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
- **Semantic MaxSim (pending):** same accepted USER2 512/32 encoder and exact Qdrant generation filter; request 11 verified candidates, remove the query SHA, then evaluate the first 10. The semantic batch was not run.

Preserve the actual post-exclusion candidate count; do not refill or resample. This is text-group-level exclusion, consistent with the preregistered distinct-text candidate unit; it is not a separate occurrence-identity ablation.

```mermaid
flowchart TD
  P[Frozen query / target pair] --> Q[Verify source query SHA]
  Q --> B[BM25: remove query SHA from roster]
  B --> BR[Rank remaining FTS5 corpus]
  Q --> L[Lexical: fetch 11 groups]
  L --> LX[Remove exact query SHA]
  Q --> S[Semantic: fetch 11 verified hits — pending]
  S --> SX[Remove exact query SHA]
  BR --> T[Evaluate Top 10]
  LX --> T
  SX --> T
  T --> A[Aggregate by arm and frozen stratum]
```

## Corrected local results — v3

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

### Interpretation boundary

- **FACT:** query self-match was present in every lexical arm's 11 prefetched groups and was excluded before Top-10 scoring. BM25 was corrected earlier in the pipeline by removing the query document from the ranking corpus.
- **FACT:** on corrected #079 local results, strict returns no candidates in 66/69 cases. BM25 OR has 14/69 Top-10 target hits; lexical recall has 8/69.
- **FACT:** removing the query text improved or preserved every observed local-arm target rank relative to the original per-case results; this is a rank correction, not evidence of independent relevance.
- **UNKNOWN:** whether corrected semantic MaxSim preserves, narrows or reverses its earlier advantage. It has not been rerun.
- **UNKNOWN:** whether any nonempty strict result is independently useful or sufficient. Target containment remains a source-linked proxy, not human relevance adjudication.
- **WITHDRAWN:** the original #078/#079 inference that nonempty strict `FOUND` suppressed fallback in a meaningful way. The App-backed observation was confounded by the same source-query-in-corpus construction.

No `auto` rule, threshold, production router, App, Gateway, Arcade worker, index generation, credential, default or serving policy changed.

## Execution and verification

- Original donor probes remain unchanged; the experiment wrapper applies only the preregistered exclusion stage and fetch-depth adjustment.
- Private v5 result files are atomically written/read back with mode `0600`: #078 SHA-256 `6baa40aac3fb25b4bb48b8392e99930403b284bcfe7432dfcbc55ae7ae267c46`; #079 SHA-256 `5e6870b43c1332ffa73bd576e1fa665186a4aed6399a577fbc70601445d2c4ac`. #079 source projection/generation identity was checked before and after ranking; its final projection remains 44,788 distinct texts / 131,411 occurrences / 637 sessions.
- 21 focused tests pass, including instrumented #078/#079 BM25 pre-ranking exclusion, FTS5 delete/rank/restore equivalence to a fresh excluded index, shared lexical-arm scoring/case serialization, semantic-adapter tests for both donor call forms (11 fetched, exact query SHA excluded before Top-10), and exact Qdrant generation postflight membership checks for #078. The two new BM25 wiring tests were observed failing before the wrapper correction and pass afterwards; the two new membership tests were observed failing before the helper was added and pass afterwards.
- Canonical tools/dev/check: DEV_CHECK_PASS; 264/264 JavaScript tests, bundle build/static check, Python QA, repository contract, App overlay, strict JSONL, Biome and Ruff pass. Full Python unittest discovery: 1,283/1,283 pass, including all 21 Experiment 080 tests. The check used a temporary CPython 3.12 environment populated from the pinned USER2 runtime lock (without PyTorch, because inference remains remote) plus requirements-dev.txt; no repository dependency files changed. SonarCloud initially found 26 duplicated lines in the experiment runner; extracting shared lexical scoring and case-record helpers removed all new-code duplication. Final PR quality gate before this narrow postflight addition: OK, new duplicated lines density 0.0% (threshold 3%). Zizmor remains advisory with 3 unsuppressed findings (2 medium, 1 informational); this is not a clean Zizmor result and those pre-existing workflow findings were not changed by this experiment.
- Actual semantic execution remains pending. The semantic-adapter tests exercise only the local wrapper contract; they do not prove remote query encoding, Qdrant readback or MaxSim ranking. Both accepted manifests contain only text_sha, matrix_sha and token_count; query vectors are not stored. #078 now performs an exact MaxSimIndex.members postflight against its validated manifest after the donor run; each #078 search already performs its own exact membership preflight. #079 retains its existing full membership preflight and postflight count. A remote semantic-run invocation was blocked by host safety systems; cause is UNKNOWN. Postcondition confirms no corrected semantic result file was created. No retry or alternate credential route was attempted. The earlier interpreter/import failures occurred before any Azure or Qdrant request.

## Next acceptance step

Complete the exact-generation semantic 11-candidate query/readback on both unchanged panels, apply the same query-SHA exclusion, verify postflight membership, and then recompute full paired metrics. Until then, Experiment 080 remains partial and cannot support a guarded-fallback or production-policy decision.
