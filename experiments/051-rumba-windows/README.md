# 051 — bounded USER2 window representation (#390)

Development subset of the pinned public RUMBA benchmark and experiment 031, not a held-out test. The first two 031 dialogues in the original SHA256 order (27,19) were frozen before scoring, all 23 eligible paired questions, 38 gold session occurrences. Reuses pinned model/runtime and data hashes from 030/031. Four deterministic document shards, two CPU threads, no external inference. Preregistration source 8c41c33; corrected CLS/SEP before any inference in f4663ca. Full 512 and 2048 token-ID prefix parity checked against official tokenizer for all 144 documents. 512 total window tokens includes prefix/specials; body capacity505, overlap64. All body streams independently reassembled. Group by original session before top-k; maximum window score. Head-tail is first/last existing window replay (not independently timed). Strict query-date cutoff and original RU source bytes as in 031. Model produces candidates, not an absence or relevance certificate.

| Direction | Gold hits@5, head512 / head2048 / head-tail / full windows |
|---|---|
| RU-RU | 32 / 35 / 33 / 35 |
| EN-EN | 32 / 34 / 34 / 34 |
| RU-EN | 30 / 33 / 35 / 35 |
| EN-RU | 33 / 35 / 33 / 35 |

Each direction has 38 gold, 23 questions; language directions are paired, not independent observations. At k10 windows hits 37/37/36/37 respectively. Four-window arms aggregate @5 139/152 vs 137/152 head2048, 135/152 head-tail, 127/152 head512. Post-hoc literal BM25 monolingual reference RU32/38 EN26/38; strongest Snowball reference not replayed (package absent in this runtime). No claim of dominance on matched byte budgets or independent relevance labels. E.g. RU-RU@5 full windows returns 2931024 original bytes vs head2048 2776220 and head-tail 2305415. Full-window max can favor long sessions, which have more chances to score well.

| Representation | Vectors | Input tokens | Measured wall (s) | Measured CPU (s) |
|---|---:|---:|---:|---:|
| head512 | 144 | 72667 | 47.018 | 69.775 |
| head2048 | 144 | 217279 | 225.775 | 349.217 |
| head-tail | 284 | 113483 | not separately measured | not separately measured |
| full windows | 893 | 425291 | 244.358 | 412.172 |

Full-window cost includes head512 reuse plus extra windows. Shared-VM wall noise, fixed order per shard, load/tokenization excluded. Body tokens371104, max38 windows/document; 140 truncated at512,60 at2048; full coverage means input token stream coverage only. No raw text, query vectors or private history committed. Reproduce in a mode0700 scratch containing pinned public RUMBA files; run windows_probe.py SCRATCH MODEL_DIR 0..3, then windows_probe.py SCRATCH evaluate > SCRATCH/result.json, then audit.py SCRATCH MODEL_DIR. Scratch vectors are disposable after receipt readback. Research only; production recipe, schema and serving unchanged. Next independent multilingual message-level technical cohort with exact source-bound targets and equal byte/slot budgets, length-stratified head-tail/window comparison before adoption.
