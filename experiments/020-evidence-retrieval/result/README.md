# Evidence retrieval CPU holdout (#390)

Six hosted standard CPU jobs succeeded in run 46718710048, source
6e1c0c61eee8df1ca29119b823bef198c0ff99d8. Fixture SHA256
302327bb4840d0db95c86e8584fa7328b5eb6c3a9473fcfa19505ea8253966e4.
40 synthetic records, 16 bilingual positive queries (8 underlying cases), four absent controls.
Frozen before inference; newly authored by the same experimenter, not independent
historical or independently adjudicated data. Explicit identifiers make lexical
retrieval strong. Hard distractors include wrong scope AND same-scope neutral records.
No evidence admission, downstream relation classification or model selection claim.

| Arm | k3 support/contradiction/complete | k5 support/contradiction/complete | k8 complete | hard k5 | seconds / 60 texts | peak RSS KiB |
|---|---|---|---|---|---|---|
| native recall | 12/10/6 | 16/16/16 | 16 | 39 | n/a | n/a |
| Nemotron Q8 | 15/14/13 | 16/16/16 | 16 | 46 | 44.192 | 14904520 |
| Qwen4 Q8 | 13/9/7 | 16/16/16 | 16 | 43 | 104.363 | 4572324 |
| Qwen8 Q8 | 14/11/9 | 16/16/16 | 16 | 47 | 65.770 | 14846828 |
| Harrier06 Q8 | 13/13/10 | 15/16/15 | 16 | 38 | 13.131 | 938548 |
| KaLM12 Q4 | 10/7/3 | 14/10/10 | 12 | 20 | 167.776 | 12264068 |

All metrics are counts over 16 positive queries. Strict whole-query search returns
no candidates here. Every dense arm returns k irrelevant candidates on each absent
query; recall also returns k on these controls. Fixed RRF top3 complete:
Nemotron12, Qwen4 8, Qwen8 9, Harrier10, KaLM7. RRF top5 complete:
16/16/16/16/13 respectively. No universal fusion improvement.
KaLM regression on original experiment 016: gold k3/5/8 20/23/29 of32,
complete k5 7/16; 48.337s/54 texts. This tests the specific community Q4
conversion and recipe, not BF16 quality or pure quantization effect.
Different hosts and model recipes; time and RAM are observed, not controlled
hardware comparisons. Nemotron and Qwen8 peak RSS rose to about 15.26/15.20GB
on this run; Nemotron swap snapshot about 2.76MB. Exact cause unknown.

Original ZIP digests verified, every manifest member and replay independently checked:
- nemotron 15526161983 7b4fd3cfdee1f0c503bc3defa26df81b1e66c670a8993b7386f4c8160b2bd0f9
- qwen4 15525697153 92c921731b49556b37b7a4ff626b8b53cbf04112d34fe2ead4679ad7bfc06737
- qwen8 15527190695 cd8f4968b216111788025ba2e2694749a02f25ef8af6ab245254895a3d6c8083
- harrier06 15525227422 1c5062d970cd3067fece4a5bbdd4baef863547694643f485598fd11edbf7b9f3
- kalm 15525877795 c0a8f490ee4fd8a4f87afda2625f752a381df2982a36c6e9e3324a681ae11693
- kalm-regression 15525042734 aec40ceb097b922772b941d0458c79dc1a8c6b73c5cb06721ee3a3353ab2daff

No weights, private data, inference API or paid runner. Next: independently
adjudicated or bounded historical queries without explicit identifiers, evaluate
structured scope-aware routing with abstention and downstream relation sufficiency.
