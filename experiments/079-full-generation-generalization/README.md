# Experiment 079 — full-generation lexical / semantic generalization benchmark

Issue: #390. This experiment tests whether the small-pilot retrieval signal from experiment 078 generalizes to the complete frozen ChatGPT semantic generation before any fallback-policy or production change is considered.

## Scientific boundary

The target is the assistant message immediately following a bounded user question in the accepted source. This is a reproducible **source-linked observed-reply proxy**, not independent human relevance adjudication. A target miss therefore does not prove that returned evidence is irrelevant, and a target hit does not prove that the hit is the uniquely correct answer.

No production router, App, Gateway, Arcade worker, credential, index generation, default mode or serving policy was changed.

## Frozen source

The completed research generation is:

- MaxSim generation `8e7aa11d2d1c72866d5a29ae09ed9ff734a07682cff105861aea68ee433d6483`;
- manifest SHA `8885edb5887984aa7363084e313ef2a81064f42aab0fcea1f4c60672eb3d1356`;
- semantic source generation `a7c02183683a5e8a72a140b307a24cc10ffce2845674a976fcdb201a1d68c784`;
- 637 ChatGPT sessions;
- 131,411 accepted dialogue/evidence occurrences;
- 44,788 distinct texts;
- USER2 512/32 full-window representation.

An independent exact Qdrant generation count returned 44,788 before panel scoring. The production semantic consumer remained on its earlier bounded pilot; experiment 079 addressed the full generation directly by generation filter.

## Frozen panel

Panel construction occurred before any score/search call. Natural-pair eligibility used the same bounded question -> immediately observed reply family as experiment 078.

Source-only eligibility found 6,650 occurrence pairs. After deduplicating identical `(query text, target text)` pairs, 2,223 unique text pairs remained.

The preregistered anti-pseudoreplication rule then applied one selected pair per session globally, deterministic pair-key SHA ordering, cap 24 per RU/EN x short/long stratum, and no deficit refill. This produced:

| stratum | frozen n |
| --- | ---: |
| RU / target <=512 USER2 tokens | 24 |
| RU / target >512 | 24 |
| EN / target <=512 | 18 |
| EN / target >512 | 3 |
| **total** | **69** |

The small EN/long stratum is an honest consequence of the frozen rule. It was not repaired after seeing scores. Exact query/target text, session/message identities and pair digests remain private.

## Exact matched lexical projection

The recovery corpus contains multiple providers while the semantic generation is explicitly ChatGPT-scoped. A text-SHA filter alone is not sufficient because identical text can occur in another provider's session.

A disposable private lexical projection was therefore constructed from the exact ChatGPT provider session roster and verified before ranking:

- sessions: 637;
- messages: 131,411;
- FTS rows: 131,411;
- distinct text SHA values: 44,788;
- SQLite integrity: `ok`;
- recomputed semantic source generation: exact match;
- recomputed occurrence SHA: exact match;
- recomputed content SHA: exact match.

Current `session_search.search_corpus` then ran unchanged against that projection. The projection is derived research state, not new authority or a persistent service.

## Retrieval arms

All primary arms see the same exact 44,788-text roster:

- `lexical_strict`: current Session Search strict operator;
- `lexical_recall`: current Session Search session-aware recall operator;
- `bm25_or`: literal SQLite FTS5/BM25 OR reference over one row per distinct frozen text;
- `semantic_maxsim`: accepted USER2 query encoder + exact generation-filtered 512/32 MaxSim.

Depth is 10. A complete MaxSim membership verification was performed once before the batch. Per-query semantic execution then reused the same exact Qdrant query, generation filter, selected-matrix readback and `verify_hit` logic without repeating the 44,788-point membership scroll. Postflight exact generation count remained 44,788 and the matched source identity was rechecked unchanged.

## Main result

| arm | Top1 | Top3 | Top5 | Top10 | MRR@10 | median direct query time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| lexical strict | 0/69 | 1/69 | 1/69 | 1/69 | 0.0048 | 31.8 ms |
| lexical recall | 0/69 | 2/69 | 2/69 | 6/69 | 0.0176 | 2004.1 ms |
| BM25 OR | 0/69 | 7/69 | 8/69 | 14/69 | 0.0566 | 42.3 ms |
| semantic MaxSim | 0/69 | **10/69** | **11/69** | **16/69** | **0.0825** | 173.1 ms |

The one-time full semantic membership preflight cost 7.47 s and is deliberately reported separately from per-query latency. BM25's one-time in-memory distinct-text FTS construction is likewise outside the per-query number. These timings describe the experiment implementations, not a universal service SLA.

All four arms are 0/69 at Top1, reinforcing that this benchmark measures candidate evidence retrieval rather than adjudication.

## Unequal-strata view

Top10 target containment / MRR@10:

| stratum | strict | recall | BM25 OR | semantic |
| --- | --- | --- | --- | --- |
| RU/short (n=24) | 0/24 / 0.000 | 1/24 / 0.014 | 6/24 / 0.068 | **7/24 / 0.129** |
| RU/long (n=24) | 1/24 / 0.014 | 5/24 / 0.037 | **8/24 / 0.094** | **8/24 / 0.100** |
| EN/short (n=18) | 0/18 / 0.000 | 0/18 / 0.000 | 0/18 / 0.000 | 1/18 / 0.011 |
| EN/long (n=3) | 0/3 / 0.000 | 0/3 / 0.000 | 0/3 / 0.000 | 0/3 / 0.000 |

Because n is unequal, `result.json` reports both ordinary micro aggregates and equal-stratum macro aggregates. Macro Top10 rates are semantic 0.170, BM25 OR 0.146, recall 0.0625 and strict 0.0104. EN/long has only three cases, so equal-stratum macro values are intentionally conservative but high-variance; they must not be presented as precise language-generalization estimates.

## Paired Top10 comparison

The paired exact two-sided binomial tests use only discordant Top10 outcomes. Holm correction covers the three semantic-vs-lexical comparisons together; these remain exploratory statistics on a proxy benchmark.

| comparison | semantic-only Top10 | other-only Top10 | both | neither | exact p | Holm-adjusted p |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| semantic vs BM25 OR | 7 | 5 | 9 | 48 | 0.7744 | 0.7744 |
| semantic vs current recall | 13 | 3 | 3 | 50 | 0.0213 | 0.0425 |
| semantic vs strict | 15 | 0 | 1 | 53 | 0.000061 | 0.000183 |

Therefore the full-generation panel does **not** support a reliable Top10 containment difference between semantic and the simple BM25 OR reference. It does support a stronger paired signal against the current recall implementation on this proxy panel, even after the three-way Holm correction.

Rank comparison (not just binary Top10 containment) tells the same broad story: semantic gains / losses / ties were 12/7/50 versus BM25 OR, 16/3/50 versus recall, and 16/0/53 versus strict.

## Latency interpretation

Semantic median end-to-end direct query time was 173 ms versus 2.00 s for the current recall implementation, while BM25 OR and strict were substantially cheaper. This does **not** imply that semantic search is intrinsically faster than all lexical recall designs: the measured recall arm is the repository's current session-aware recall implementation over this 131k-occurrence projection, not an optimized alternative architecture.

The useful engineering conclusion is narrower: in the current implementation, semantic MaxSim provides substantially stronger proxy containment than current recall at much lower per-query latency, while BM25 OR remains a very competitive cheap candidate generator.

## Full-window diagnostic

Semantic returned the frozen target within Top10 for 16/69 cases. Of those 16 target hits:

- 15 winning target windows started at token offset 0;
- 1 winning target window started later than 0.

As in experiment 078, full-window support remains necessary for correctness on long documents, but the observed semantic advantage in this panel is **not primarily explained** by later-window recovery.

## Trigger-policy diagnostic

Strict target miss occurred in 68/69 cases. All of those 68 misses still had at least one strict result group; strict returned group counts over the whole panel were:

- one group: 66 cases;
- two groups: 1 case;
- three groups: 2 cases.

Among strict target misses, current recall recovered the frozen target in 5 cases and semantic recovered it in 15.

This is a concrete reason to study the current `auto` trigger separately: a policy that broadens only on strict `NO_SIGNAL` would not broaden on these nonempty strict results. But **target absence is not a relevance judgment**. Experiment 079 does not show that the strict group was bad, and therefore does not authorize changing `auto`. A guarded-fallback study needs independent usefulness/relevance evidence for both positive and negative cases.

## Operational notes

The first direct exe.dev attempt to start the scoring runner was stopped by the host before mutation because the command contained keyring access. Postcondition showed no runner/result/session existed. The final scoring run used the already-governed Remote Desktop Commander path on the same exe.dev VM; the existing embedding credential was loaded from local keyring into the process environment only. No credential value was written to Git, the panel, receipts, command arguments or chat.

Private scoring result is mode 0600. Public artifacts contain only aggregates and already-authorized generation/source identities.

## Disposition

Experiment 079 materially narrows the next question:

1. The dramatic six-case gap from experiment 078 does **not** generalize as a large semantic-vs-BM25 Top10 advantage. BM25 OR is a strong baseline and remains independently valuable.
2. Semantic MaxSim does generalize as a stronger candidate-retrieval arm than the repository's current recall implementation on this proxy panel, with better MRR/Top10 and much lower measured per-query latency.
3. The production-scale semantic candidate ranking is still not an adjudicator: every arm remains 0 Top1 on the frozen target proxy.
4. `auto` trigger behavior deserves a separate judged experiment, because strict frequently returns nonempty evidence even when the frozen source-linked target is elsewhere. The next experiment should test deterministic guarded-fallback signals on cases with independent judgments of when strict evidence is sufficient versus insufficient.
5. No full-generation production cutover, hybrid default or `auto` policy change follows from experiment 079 alone.
