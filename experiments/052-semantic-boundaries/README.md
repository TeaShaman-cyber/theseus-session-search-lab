# 052 — semantic window coverage and boundary diagnostic (#390)

Preregistered in #390 before inference. Frozen synthetic probe 9dca92b8053c368bbd59b6c8a490fe148f2dd02d uses pinned offline USER2 FP32 from 031/051, two CPU threads. Six distinct technical facts arranged in three confusable pairs (decisions, recovery instructions, causal diagnoses), RU and EN. Each fact occurs once in an otherwise identical 1200-body-token filler stream within its language. Positions 48,244,500,650,1012,1140; 72 source documents, 12 query vectors, 144 paired retrieval cases per arm, six candidate sources per case. Complete arms independently reconstruct each body, preserving overlap and prefix/special tokens. This is intentionally artificial, not a population sample. Source count and body tokens are matched, not natural text bytes. Group maximum scores by original source. Deterministic ID tie-break plus unambiguous Top1 and conservative Top3 (worst rank among ties). 24 scalar rank audits per arm; all paired gain/loss/tie and group totals checked.

| Total cap / overlap | Whole fact present in one window | Unambiguous Top1 | Guaranteed Top3 | Logical vectors |
|---|---:|---:|---:|---:|
| 256/0 | 120 | 73 | 141 | 360 |
| 256/32 | 144 | 66 | 142 | 432 |
| 512/0 | 120 | 67 | 138 | 216 |
| 512/32 | 144 | 67 | 138 | 216 |
| 512/64 | 144 | 68 | 139 | 216 |
| 1024/64 | 144 | 65 | 137 | 144 |
| Head | 48 | 23 | 59 | 72 |
| Head-tail | 96 | 45 | 106 | 144 |

All metrics are out of 144. Head and head-tail are replays of 512/64 first/last windows, not separately timed. At position650, head-tail had 24/24 target ties, zero guaranteed Top3; ordinary Top3 was 12/24 from tie-breaking alone. The six complete arms gave 23 or 24 guaranteed Top3 there. No-overlap arms preserve all tokens but split the entire fact at a targeted boundary in 24 cases. 32-token overlap repairs all tested fact intervals; this is not a guarantee for arbitrarily long facts. Full token coverage is distinct from full fact containment and correct retrieval. Even the best complete arm achieved only 73/144 unambiguous Top1; embeddings do not reliably distinguish confusable decisions. No claim of superiority on natural conversations. Synthetic timing encodes each unique input window once within each arm, so cost is not comparable to an index with largely unique windows.

## Local aggregate cost sample

Preregistered separately in #390. Read-only retained accepted projection, current source implementation 129006fb313a4b48c1b4a240219838d670556d77. Capture generation under existing lock; take first 1024 distinct texts by canonical SHA order, independent of length and retrieval results. Pinned tokenizer, no model inference, all source token streams reassembled; source file stat unchanged, mutation lock released. 106070 distinct texts / 205810 occurrences in projection. Median120, p90 942, p95 1258, p99 2438, max5073 total tokens including prefix/specials; 795/1024 fit cap512. Source freshness not established. No private identifiers, source texts, hashes or vectors in receipts.

| Representation | Logical vectors | Logical input tokens | Exact unique window inputs |
|---|---:|---:|---:|
| Current truncated512 | 1024 | 220748 | 1024 |
| 256/0 | 2052 | 357537 | 2050 |
| 256/32 | 2171 | 395074 | 2171 |
| 512/0 | 1419 | 353106 | 1419 |
| 512/32 | 1435 | 366370 | 1435 |
| 512/64 | 1452 | 380729 | 1452 |
| 1024/64 | 1144 | 358861 | 1144 |

512/32 gives +40.14% logical vectors and +65.97% input tokens relative to truncated512; 1024/64 gives fewer vectors, not demonstrated lower inference time. Exact identical token-window reuse within this distinct-text sample is negligible (only two duplicates in 256/0). Cross-generation reuse is a separate mechanism. This estimates representation costs, not inference latency, actual storage, full-corpus totals or quality. No model or schema/default change.

## Reproduction

`PYTHONPATH=. python -m unittest discover -s tests -p test_semantic_boundaries.py`

Pinned USER2 environment: `HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false python experiments/052-semantic-boundaries/boundary_probe.py MODEL_DIR`.

Local cost sample: run `sample_cost.py CORPUS MODEL_DIR` with PYTHONPATH pointing to the separately checked-out recorded current implementation plus its pinned OTel dependencies, using the same offline USER2 tokenizer runtime. The script does not copy source artifacts or print contents. First attempt lacked OTel dependency; reused existing pinned local dependency path and succeeded. Source snapshot may change; compare counts only on an equivalent verified retained projection. No private source material committed.

Disposition: reject head-tail-only as a coverage-preserving default. Retain 256/32, 512/32 and 1024/64 as informative cost/quality candidates, alongside current512 and the full independent lexical route; no winner or adoption. Next qualify on independent source-bound multilingual message-level technical cases, including exact final versus rejected decisions, middle/boundary-only facts and matched candidate/byte budgets. Preserve explicit evidence and do not treat dense candidates as adjudication.
