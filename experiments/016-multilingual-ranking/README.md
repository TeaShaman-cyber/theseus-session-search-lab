# Multilingual ranking CPU pilot (#390)

Research only. Same model families as the local Hindsight multilingual
stack, quantized AVX2 ONNX artifacts at exact public Apache-2.0 revisions
in ranking_probe.py. Not equivalent to the historical Torch runtime.

Pre-inference frozen fixture: 36 synthetic source messages, eight
matched EN/RU query pairs, two exact source IDs required per pair, one
exact lexical control and one absent-topic control. Every document is
an accepted synthetic capture and has a verified message-source link.
No real history. No serving/index migration.

Compare actual current local flat strict and recall, dense cosine
(mean-pool masked token output, L2 normalized), fixed RRF(60) on top-8
lexical recall+dense, and mMARCO cross encoder on lexical-only and
hybrid pools. Same top-8 returned candidate budget; report k=1,3,5,8,
required evidence recall, complete packets, irrelevant rows, reciprocal
rank and serialized source-text bytes. No tuned threshold, no evidence
promotion. Quantify absent-control noise separately: no score means
authority or absence. Historical experiment 003 reruns unchanged as
baseline control, not a neural comparison. The common corpus isolates
message retrieval and does not model multi-message session cap effects,
ANN scale, deduplication, or production federated routing. English
documents intentionally exercise cross-language retrieval.

CPU runner opt-in by exact branch+commit marker. No hosted model API,
private text or durable weights. Dependencies reuse the hash-locked
Python 3.12 closure from Dreaming Worker main 723c085ab382b1a3a7697ab5815f63c209286e77.
Full scores retained for offline rank replay; timing is measured, not
a deterministic golden result. No agent answer accuracy measured.

Run tests: python -B -m unittest discover -s tests -p test_multilingual_ranking_cpu.py
Run replay: python -B experiments/016-multilingual-ranking/ranking_probe.py verify RECEIPT

## Observed result

GitHub Actions [46586133297](https://github.com/TeaShaman-cyber/theseus-session-search-lab/actions/runs/46586133297)
SUCCESS at exact source d913a5a80e76287458ebaa6729f2b26150eb99f9.
Artifact 15455964130 ZIP SHA256
2ea36b287658b6d41d678a8490ab8c2b24a52e077222ab8be9b3fed495c41b09.
All seven receipt members verified, primary summary replay byte-identical.
Original 003 control PASS 7/7. Independent set-based audit in audit.json.
The 16 engineering queries exclude both controls.

| Arm | Required IDs at 5 /32 | Complete /16 | Irrelevant returned | UTF-8 source text bytes |
|---|---:|---:|---:|---:|
| strict | 0 | 0 | 0 | 0 |
| recall | 10 | 3 | 34 | 3074 |
| dense | 18 | 6 | 62 | 5679 |
| hybrid | 20 | 6 | 60 | 5663 |
| lexical cross | 11 | 4 | 33 | 3112 |
| hybrid cross | 21 | 7 | 59 | 5682 |

At k=3, hybrid cross reaches 16/32 required IDs, four complete
packets, versus recall 8/32, two complete packets. At k=8 both
hybrid arms reach 23/32 and nine complete packets; reranking cannot
restore evidence absent from its pool. At k=5 paired gains/losses
versus recall: dense +8/-1, hybrid +8/-0, hybrid cross +9/-0.
On Russian queries, recall reaches 2/16 required IDs, hybrid cross
9/16; the matched authored English recall control reaches 8/16.
Thus language translation/query planning is a competing baseline,
not yet a controlled Azure-query-planner comparison. English
hybrid cross reaches 12/16. Lexical-only cross encoder gains one
required ID overall; one query regresses. The exact anchor remains
first in all arms. Absent-topic control: strict and recall return
nothing, dense/hybrid/hybrid cross each return eight irrelevant
candidates. A nearest neighbor is not evidence or a proof of
presence; no semantic score is an authority gate.

Measured on AMD EPYC 7763, four vCPUs, two ONNX threads:
median strict 0.571 ms, recall 0.999 ms, dense query+dot products
8.303 ms, hybrid-pool cross encoding 68.138 ms. Median sum of
measured recall+dense+cross phases 77.903 ms, excluding fusion,
sorting, network, serialization and index persistence. Model
initialization dense 1.053 s, cross 0.962 s; embedding 36 messages
187.6 ms. Whole probe wall 5.42 s, peak RSS 979672 KiB.
This is not a production-scale latency or ANN/storage benchmark.

## Disposition

Positive candidate-discovery signal, not downstream model or agent
accuracy. The complete evidence-packet count is a retrieval upper
bound for tasks needing both gold IDs. Hybrid retrieval returns
more irrelevant source text in absolute terms: 59 vs 34 rows and
5682 vs 3074 bytes at k=5. Smaller fixed k is not equal actual
context cost when lexical search underfills. No new threshold tuned
on these examples. No evidence that mandatory reranking earns its
cost across languages or at scale. Keep exact retrieval, provenance,
revision/coverage eligibility and absence handling outside semantic
ranking. Next compare against translated/planned lexical queries on
a new held-out set, and test the same downstream agent receiving
each candidate packet with equal context budget. Do not select or
deploy production embeddings from this authored diagnostic.

Historical runner summary remains unmodified in result/summary.json.
Corrected summary-v2.json excludes the exact control from engineering
aggregates and uses math.fsum for portable MRR computation. Verification
requires all seven original baseline controls to pass. The independent
engineering audit and reported counts above are unchanged.

## Same-agent follow-up protocol (#390)

Reuse the frozen retrieval receipt (SHA256
4cb0022b929d35ec13ae0dd6c86d66c7e7fe850270332b2205ee78d257739f77).
Phi-4 Mini Instruct Q4_K_M, exact same weights and llama.cpp runtime
as Dreaming Worker #157; public CPU runner. Three arms recall, hybrid,
hybrid_cross, rotated arm order, top five or fewer records, same
1024-token prompt ceiling and 8 output tokens, no padding, no retries,
temperature zero, seed 7. Actual prompt tokens differ; report them.
16 reused engineering questions and one absent-topic control, 51 calls.
No exact-positive control because it requires only one source.
Model emits two distinct source letters or D (defer); gold IDs are
not in the prompt. Score exact two-ID selection, wrong selections,
defer on incomplete evidence, missed available evidence and invalid
outputs. Evidence-packet completeness is a separate oracle, not the
model result. This is a bounded evidence selection task, not
unconstrained hypothesis generation or correctness on real history.
No new model or store production dependency. Receipt retained on
runner and exported for offline verification.

### Same-agent observed outcome

Run [46588095199](https://github.com/TeaShaman-cyber/theseus-session-search-lab/actions/runs/46588095199)
SUCCESS, exact source a60deeaab8df4a6f7829ed05826740f41daa7d41,
artifact 15458491266, ZIP SHA256
d9eba423a9e37c9c992bcaaac73c8d60b4276ffde3bdb9e11470218e2c637cc3.
51/51 admitted responses, all finish=stop. Exact artifact manifest,
historical receipt and summary retained. Independent audit agrees.

| Arm | Available gold pairs | Grounded | Wrong selection | Correct defer | Duplicate reference (invalid) | Input tokens |
|---|---:|---:|---:|---:|---:|---:|
| recall | 3 | 1 | 6 | 8 | 2 | 1944 |
| hybrid | 6 | 3 | 8 | 0 | 6 | 2527 |
| hybrid cross | 7 | 3 | 11 | 0 | 3 | 2530 |

17 queries per arm include one absent control; no missed-available
defer in any arm. All invalid outputs were repeated source letters:
the grammar admitted repeats, the deterministic verifier rejected them.
Both hybrid arms select irrelevant evidence for the absent control,
while recall defers. The hybrid result increases exact grounded
selection by two but increases unsupported selections and loses
abstention. Reranking adds no grounded selection in this run.
The model is not authorized to accept any conclusion. Reused authored
diagnostic, tiny corpus, English documents, one small model, same
maximum rather than equal actual input lengths. No general downstream
accuracy or production qualification claim. Wall 146.05 s including
all 51 calls; process RSS excludes separate llama-server.
