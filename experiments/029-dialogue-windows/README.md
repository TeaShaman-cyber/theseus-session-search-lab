# Dialogue windows and cross-language retrieval (#395 / #390)

029 preregistration: https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/395#issuecomment-7342106840.
Same pinned GroupAssistBench 026 sample, 32 Chinese questions, 182 source
message gold occurrences, 21 real group histories, exact file/sample hashes
validated, strict original turn cutoff. Noncommercial research, no private
user chats, external inference, raw data or vectors published. Upstream
pseudonymized/reworked histories, local contact-pattern masking and omitted
speaker metadata; not proof of complete anonymization. English reference
provided by publisher, machine translated with GPT-5.5; all turn positions
aligned, no empty English projection of a nonempty selected Chinese message.
English gold transfers by source identity, not independent evidence-span or
translation-quality judgment. No English query translations: all queries
remain Chinese. This is cross-language retrieval, not a test of English
monolingual search or Azure Translator.

## Design

Rank individual nonempty messages or fixed nonoverlapping blocks of five
consecutive nonempty messages (stride five, final partial block allowed).
Only within each query's original history prefix, never index future messages
for that question. Keep source positions; deduplicate occurrences on output.
Whole-block admission, skip blocks that exceed remaining budget, continue to
next ranked unit, no gold-aware selection. Cap 150 ranked units considered
per arm. Final caps 5/20/50 source messages crossed with 4096/16384 UTF-8
bytes of ORIGINAL masked Chinese text. Bytes exclude source-ID metadata,
transport and model tokens. Same caps, actual use may differ; no equal-work
claim. Separate equal-unit-count diagnostic is not a fair context-budget
comparison. This is fixed chronological segmentation, not learned semantic
chunking. No relation/sufficiency or answer quality evaluation. No new
production index.

Lexical: same CJK bigram BM25 recipe as 027, source-position output rather
than exact-text group cap. Local E5: same official multilingual-e5-small
INT8 weights/tokenizer, 512-token cap, query:/passage: prefixes, attention-mask
mean pooling, L2, float32 storage/float64 cosine; length-aware batches,
CPUExecutionProvider, 4 threads. Scores can differ from 027 due to packing,
quantized batch numerical behavior or hardware; not an exact replay of 027.
Four standard CPU jobs, all successful, run 46859094758 source
222b38ba596e66258672558712e71cef413bee0f. Each arm independently validates
complete vector shape/finite/norm and first-case scalar vs matrix ranking.
No raw vectors retained or exported; independent numerical replay on exe.dev
requires regeneration. Only aggregate receipt artifacts, verified ZIP and
member hashes, no raw source examples. Inference and ranking local to runner.

## Results, cap 16384 original UTF-8 bytes per question

| Arm | Hits @5/20/50 messages (of182) | Complete @5/20/50 (of32) | Actual bytes @50 |
|---|---|---|---:|
| CJK single | 16 / 32 / 56 | 5 / 5 / 7 | 218400 |
| CJK window5 | 11 / 28 / 46 | 4 / 9 / 12 | 213603 |
| E5 Chinese single | 7 / 25 / 55 | 1 / 3 / 6 | 149280 |
| E5 Chinese window5 | 11 / 24 / 37 | 4 / 6 / 7 | 185784 |
| E5 English single | 3 / 11 / 27 | 0 / 0 / 3 | 239835 |
| E5 English window5 | 2 / 10 / 25 | 0 / 1 / 3 | 249020 |

At m50/16384 lexical windows gain full packages on seven cases and lose
on two (net +5), hit counts gain on11 and lose on5. At m20/16384 full
packages gain on5 and lose on1. Paired aggregate diagnostic is post-hoc,
computed by rebuilding cases(root,'zh1'/'zh5'), ranking CJK via rank_lexical
(...,True,50), applying pack and metrics separately for each query/cap,
counting signs of window-minus-single hits/complete. Not independent holdout.
All caps and per-stratum counts in receipts. Some tighter byte caps improve
hits because skipped large units leave room for lower-ranked units; this
packing heuristic is not monotone across budgets. Chinese original outperforms
English-reference cross-language arms on this sample, not proof translation
cannot help. Blocks help some complete-packet metrics, but single messages
find more total gold at high budgets. Preserve both as candidate operations,
no universal segmentation decision or new mandatory route.

| E5 arm | Unique docs | Vectors (incl32 queries) | Truncated inputs | Encode seconds | Peak KiB |
|---|---:|---:|---:|---:|---:|
| zh1 | 18795 | 18827 | 418 | 59.357 | 984452 |
| zh5 | 3960 | 3992 | 310 | 84.499 | 993872 |
| en1 | 18910 | 18942 | 521 | 84.678 | 1074136 |
| en5 | 3960 | 3992 | 467 | 104.644 | 1079940 |

Windowing reduces vector count but increases fraction of truncated inputs,
and did not reduce observed encoding wall time. Different runner hosts,
sequence lengths and batch packing, not controlled throughput comparison.
Full source texts returned when a block is selected even if its embedding
input was truncated; no claim that every returned message influenced score.
Only prefix-bounded fixed windows tested, no overlapping/adaptive windows,
no model selection or production deployment. Next test position-preserving
single+window candidate union at equal source budget, then local query
translation or bilingual data with native translated queries, and stronger
models where justified. Avoid tuning on this small stratified pilot alone.

Artifact provenance (ZIP SHA256):
- zh1 15591623432 5ed1bfae31b4b52f02436871c50fb2171a41136d9d255cbf3a2e60387be75f40
- zh5 15593510445 e16e5fc337676f54a94ebf8aa136e4de6a5075d2307f26f46a5f1c6a669d852c
- en1 15592267576 ba739b0ca49cdab3b18dbc1bf6da47ec207685cd35a4e4a19e3fbb5ac7a3a0f2
- en5 15592083647 604aa3ef9a6f8236d67591a01796fa21ee2aedb451c00328b2ee7f6f9b1e0ebd

Replay: prepare exact six dataset files and E5 model/tokenizer as in 027 in
mode0700 GROUPASSIST_SCRATCH; install observed requirements in isolated venv;
run window_probe.py lexical, or dense ARM THREADS. Lexical replay exact match;
dense vectors are private ephemeral process memory; regenerate to verify.
