# CPU embedding family comparison (#390)

Research only. GitHub Actions run 46716432140, source d554f02eec3fb7696903645f8c894e4ad20a369b. All three standard ubuntu-24.04 CPU jobs succeeded. Same frozen experiment 016, 36 synthetic documents / 18 queries; 16 positive query cases, 32 required source IDs, 2 controls. Four threads, 2048 context, Q8_0, llama.cpp b12900, model-specific documented last pooling and English retrieval instruction on queries; bare documents. No hosted inference, private data, production or paid runner. Harrier is a community GGUF conversion, not independently compared against original checkpoint.

| Model | Gold k3/k5/k8 | Complete k5 | RU/EN k5 | 54 text requests s | Server peak KiB |
|---|---|---|---|---|---|
| Nemotron 8B (previous CPU run) | 28/31/32 | 15/16 | 16/15 | 60.344 | 8655396 |
| Harrier 0.6B | 22/26/30 | 10/16 | 13/13 | 2.864 | 1626324 |
| Qwen3 4B | 28/31/31 | 15/16 | 15/16 | 32.368 | 4571964 |
| Qwen3 8B | 27/31/32 | 15/16 | 15/16 | 117.143 | 8257528 |

Timing is sum of three batch HTTP wall times, on different runners, not controlled hardware or end-to-end single-query latency. Gold k5 paired vs Nemotron: Harrier 0 gains/5 losses/11 ties, Qwen4 and Qwen8 each 1 gain/1 loss/14 ties. MRR at5: .96875/.80729/.86458/.85417 respectively. All exact anchors first; all absent controls return eight irrelevant candidates. Different model recipes are intentional, not a pure model-size ablation. Tiny reused fixture; no model qualification or winner selection.

Artifacts, each ZIP SHA256 and all original manifest member hashes independently verified; original manifest and server log retained, independent ranking and offline replay pass for all three:
- Harrier 15524675876: 61969d287b19718b23296ecd5fdcfe0101cd05667289eb9f676ee8aba4f19639
- Qwen4 15524730930: aecd3c750259b7618f1a6e8dc26e1dc36af1d05258070e2977e24d95a4110457
- Qwen8 15524173797: a5eb8212ed33d8cb59e22c0615f408313a9c3757f1502d008c92b4a0c8484897

No weights stored. Next: freeze separate bilingual engineering holdout, compare evidence packets/counterevidence and downstream sufficiency at matched budget. Consider KaLM 12B and Harrier 270M, 27B separately; license/format and actual resource checks required. Nemotron quantization and throughput research remain independent; persistent query serving is a separate architecture decision.
