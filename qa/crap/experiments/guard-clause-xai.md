# Guard clause pilot (#355)

Hypothesis: replacing else/elif with guarded continuation helps code quality.
One selected CRAP hotspot, not a population-wide or LLM productivity result.
Baseline main: 5f38ac1f3f90da8e7a92307d91f9993cdaa6b95f.
The baseline report was measured on its byte-identical XAI source at #354 head
0fb3ed982b53da511e04a37ddcb44620e3583340. No changes to production corpus.

## Matched experiment

| Arm | Commit | CC | Branches covered/total | CRAP |
|---|---|---:|---:|---:|
| Baseline | 5f38ac1 | 32 | 31/44 | 58.4102 |
| Additional tests only | d460dd6 | 32 | 35/44 | 40.7633 |
| Same tests, guard clauses | 6d1c182 | 32 | 35/44 | 40.7633 |

The latter two reports use the native qa/crap/run.sh workflow with identical
test sources and pinned toolchain. The counts match; branch identities across
changed source are not assumed identical. Added six characterization tests.
765 Python tests passed; canonical DEV_CHECK_PASS. No behavior change intended.

The parent-link classification in _response_graph changes two AST If nodes
with orelse to independent if/continue; If count remains 17, continue count
1 -> 3, function source lines 71 -> 72. These are syntax counts, not an
implementation of Sonar Cognitive Complexity. No measured CRAP improvement
from guard syntax alone.

Differential: 6,171 generated graphs (0–3 nodes, malformed/null/external/internal
parents, all wrapper permutations, children hints absent) returned equal
results or exception type/message. Six paired targeted mutants killed in
each arm. Two guard-specific missing-continue mutants also killed. Not
exhaustive proof or an exhaustive mutation score.

AST audit: 20/29 Python units with CRAP > 30 contain no statement-level
if with orelse; 9 contain one or more; all 29 resolved to exact function
line positions. Conditional expressions are excluded from this count.
This is a prioritization signal, not evidence that else causes high CRAP.

## Reproduce

Use the environment in qa/crap/README.md, with separate clean checkouts at
each arm. Run qa/crap/run.sh with a fresh output path for each arm. Compare
_response_graph in crap.json. From the experiment branch root:

    python qa/crap/experiments/guard_clause_xai.py d460dd6 6d1c182

This executes only extracted functions and synthetic contract tests. It
does not modify source files or access real data.

## Disposition

Keep experiment separate. No global no-else rule, no main merge, no deploy.
Prefer guard clauses when they actually remove nesting or redundant branching;
do not replace coherent mutually exclusive alternatives merely to remove a
keyword. Assess further deeply nested hotspots separately. LLM review speed,
error rate, token usage and cognitive complexity have not been measured here.
