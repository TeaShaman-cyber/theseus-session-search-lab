# Grouped Session Search CLI semantic candidate pilot (#390)

Frozen execution source f26a029fc10a9af819fdf62cc23e8603d33498fa.
This is a research companion, not a new serving flag or deployment.
The original native CLI is unchanged. No Neon, MCP, Qdrant or private
conversation data touched. The only hosted inputs are the authored,
fictional fixture in cli_fixture.py.

Ten accepted synthetic capture sessions, 39 message occurrences,
36 distinct texts, eight bilingual query pairs and two controls.
Actual `python -m session_search.search` subprocess calls for strict,
recall and one prewritten lexical anchor per question; identical top-5
limit. The anchor is an oracle-assisted control: authored with knowledge
of the source texts, not a measured autonomous query planner.
Semantic arm uses BGE-M3 1024-dimensional hosted embeddings, exact
cosine over unique texts, and native exact-text grouping of eligible
accepted messages. Every candidate occurrence is checked against
the source roster; native `session_search.session_read` independently
reads all ten full synthetic conversations. Fixed recall+dense RRF is
a separate arm; no tuned thresholds.

## Observed results

| Arm | Required IDs /32 | Complete pairs /16 | Irrelevant groups | UTF-8 text bytes |
|---|---:|---:|---:|---:|
| strict | 0 | 0 | 0 | 0 |
| recall | 7 | 1 | 44 | 4420 |
| authored anchor | 26 | 10 | 6 | 2916 |
| BGE-M3 semantic | 23 | 7 | 57 | 7024 |
| recall+dense RRF | 21 | 6 | 59 | 7114 |

Each language has 16 required IDs. On RU queries recall finds 3,
BGE-M3 12, authored anchor 13. On EN recall finds 4, BGE-M3 11,
anchor 13. Exact control: all arms find both required sources.
Absent control: strict and anchor empty; recall one irrelevant group;
semantic and RRF five irrelevant groups. Retrieval never proves
absence, acceptance, or correctness.

The semantic arm recovers coverage-b on both coverage-en and coverage-ru
where the authored anchor misses it. This is the warning that a miss in
a partial conversation slice does not establish historical absence.
Exploratory union of anchor and semantic *gold sets* gives 28/32 IDs
and 12/16 complete pairs; NOT a fixed-five retrieval arm, can use up
to ten groups, not a preregistered or qualified fusion policy.
Plain lexical retrieval with a well-chosen anchor remains a strong
control. Do not automatically replace it with semantic retrieval.

54 new hosted embeddings in three batches. Provider raw metadata:
1368 input tokens, 1.4700363 Neurons. Account usage before the run
1557.6273054110366 Neurons, after read identical (analytics lag or
omission). Actual invoice unknown. Median measured native CLI
subprocess times recall 125.57 ms, anchor 112.53 ms; semantic cosine
phase 5.16 ms on 36 precomputed vectors only, excluding query inference,
process startup and index creation. Not production latency or scale
evidence.

## Verification and disposition

Original result and vectors with exact raw provider response bytes
(compressed) saved under result/. Manifest SHA256
e93af8510634f89e221ce6e79e07d97fa08e07c1d1a9e2af50c4725668c24447.
Offline audit reconstructs the native corpus from the frozen fixture,
re-runs actual CLI calls and conversation readback, independently
recalculates cosine order and source identity coverage, binds all
request/response hashes, and compares every recorded result group.
No network call in replay. Run:
`python -B experiments/019-cli-semantic-sidecar/audit.py`.
Five focused tests, including exact archived replay.

Result: candidate-discovery benefit on fresh authored synthetic data
relative to natural-language CLI recall; no proof of benefit on the
private historical corpus or autonomous agent performance. Keep the
lexical path and accepted-message authority. Explore semantic fallback
as an opt-in candidate path with bounded context; compare against an
actual blind query planner and a held-out historical test before
serving integration. No production decision or private cloud egress.
