# 053 — real observed-reply window comparison (#390)

Preregistered in #390, frozen probe fa15c007912604d57a9d91341efc8ce3fbecaf76, accepted reader 129006fb313a4b48c1b4a240219838d670556d77. Reuse 032b natural technical question / first observed reply proxy, disjoint session-size range (61–120 vs 12–60 messages). Deterministic SHA selection, up to three distinct sessions per query-language and reply-length stratum. 102 eligible sessions, 69 RU questions, no EN. Six selected partial sessions, three short and three long replies. Closed 66-text pool of targets and deterministic distractors; selected question texts excluded. No relevance or score-dependent selection. Current provider freshness unknown.

| Arm | Top1 | Top5 | Top10 | 16KiB prefix | Document wall s |
|---|---:|---:|---:|---:|---:|
| BM25 OR | 2 | 4 | 4 | 4 | not timed |
| head512 | 3 | 6 | 6 | 6 | 6.326 |
| 256/32 | 1 | 6 | 6 | 6 | 8.326 |
| 512/32 | 3 | 6 | 6 | 6 | 9.657 |
| 1024/64 | 3 | 6 | 6 | 6 | 11.694 |

All metrics out of six; 12 question/reply and 66 pool occurrence readbacks, 24 independent scalar ranking audits, exact complete-arm token reassembly, DB SHA unchanged, lock released. Source prefix budgets 16/64KiB and at most ten distinct texts, no skipping, metadata excluded. Equal maximum budgets, not equal realized bytes. Encoding CPU times and logical/unique vector counts in result.json, fixed order, shared VM; excludes model load/tokenization. No morphology replay. Observed next reply is not independently judged relevance or middle-position recall. No population or multilingual natural-recall claim. All raw data local, no external inference or production changes.

Reproduce with pinned offline USER2 environment from 051, PYTHONPATH pointing at a separate checkout of the recorded accepted reader plus its pinned OTel dependencies. `python probe.py CORPUS MODEL` (optional `preflight` to check cohort and source readback without inference). No source material or private identifiers in output. Follow-up 054 separately checks source excerpts outside the truncated head.
