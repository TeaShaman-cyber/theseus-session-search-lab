# Symbolic routing diagnostic (#395, #390)

Research-only offline replay of verified 020 and 021 archives on the same
40 synthetic documents. Policy specified before this replay, after seeing prior
experiment outcomes: this is a retrospective diagnostic, NOT independent
held-out qualification. No provider requests, production or schema changes.

Scope terms in this pilot are literal alphanumeric IDs and numbers extracted
from the query; eventual caller should provide typed structured scope. This
is not an entity resolver, timestamp resolver or general natural-language
parser. Exact token containment is not proof of actual component/generation
identity; e.g. numbers with different meaning may collide. Scope filters operate
on existing recall top8, not the full corpus. No match means scope not observed
in that bounded window, never absence. No relevance, contradiction or sufficiency
admission. Unknown/partial/stale coverage returns no candidates in this policy;
unavailable dense route returns explicitly degraded lexical candidates.
For unanchored paraphrases, recommend direct dense discovery with unresolved scope.

| Dataset / method | complete k3 | complete k5 | absent candidates k3 | text bytes k3 |
|---|---:|---:|---:|---:|
| anchored recall | 6/16 | 16/16 | 12 | 6425 |
| anchored Nemotron | 13/16 | 16/16 | 12 | 7156 |
| anchored policy | 16/16 | 16/16 | 0 | 5700 |
| paraphrase Nemotron | 16/16 | 16/16 | 12 | 7549 |
| paraphrase policy | 16/16 | 16/16 | 12 | 7549 |
| paraphrase Harrier + actual Azure bilingual | 8/16 | 11/16 | 12 | 7827 |

Across 40 queries (32 positive, 8 absent), policy k3 32/32 complete vs 29/32
Nemotron, 12 vs 24 false absent candidates, 13249 vs 14705 text bytes (~9.9%
less); k5 32/32 both, 17082 vs 21894 bytes (~22.0% less). This is equal final
candidate cap, not equal examined candidate or exact model-token budget.
20 logical dense recommendations instead of 40; 20 lexical recommendations
plus local filtering. No claim about actual network calls, latency or savings
in deployment: retrieval orders are archived and no new inference occurred.
The two fixture variants share cases and documents; totals are descriptive,
not independent observations. Strong dense retrieval remains the direct
baseline for unanchored queries; no unconditional Azure or RRF call.

Replay: python3 -B experiments/022-symbolic-routing/routing_probe.py
Decision: KEEP diagnostic, DEFER production router. Next independent cases
with ambiguous/reused IDs, mixed scope, scope absent, incomplete coverage,
missing candidates, cross-language variants, and source readback. Compare
server-side exact filters and direct agent query planning, then actual context
budget and downstream relation/sufficiency. No new service justified yet.
