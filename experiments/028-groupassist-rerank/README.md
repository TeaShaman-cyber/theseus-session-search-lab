# Real dialogue shortlist reranking (#390 / #395)

GroupAssistBench 026 sample and source hashes fixed, all 32 queries / 182
publisher gold message occurrences, same cutoff and masking. Noncommercial
research; no raw messages, profiles, vectors or per-case records published.
First bounded reranking pilot, NOT full-corpus dense retrieval. CJK BM25
first 20 occurrence candidates per query (629 occurrences, 599 distinct
masked documents); 32 gold occurrences within this shortlist. No gold used
in ranking. Final k=5/10/20 distinct text groups; all occurrences of selected
texts within the shortlist preserved. Source positions retained. Candidate
selection differs from 027 which grouped from up to 3k occurrences. Model
recipes use prior exact pinned GGUF weights, llama.cpp b12900, cosine,
model-specific prefixes and pooling. Tokenization add_special=true and
parse_special=false; cap first 512 tokens, no silent over-limit text.
Reference: https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/390#issuecomment-7336384388.

## Harrier Q8 local result

| k | CJK hits | Harrier rerank hits | CJK complete | Harrier complete |
|---|---:|---:|---:|---:|
| 5 | 16 | 14 | 5 | 4 |
| 10 | 18 | 24 | 5 | 4 |
| 20 | 32 | 32 | 5 | 5 |

At k10 Harrier gains six gold occurrences, improves five cases and loses
three, final distinct-text bytes 50886 vs59838. Full packets decrease.
No claim of superior full-corpus retrieval. 631 vectors validated with
contiguous roster, file hashes, dimension1024 and L2 norms, independent
NumPy vs scalar full shortlist ranking (629 candidate occurrences), offline
replay matches. Two CPU threads. Initial context2048 (4 slots) works for
first500 inputs, then HTTP400 context reproduced on longest4. Increase
context to4096; keep input cap512. All final chunks complete, no partial
ranking admitted. Exact source b03096a131256733ff4a86920c906614eb9b5ce2 plus
context fix; local aggregate records actual context per chunk. Context
setting differs across blocks; no numerical invariance claim. Server log
disabled, loopback only. Timings include request/validation and termination
but not dataset/model download or failed attempts. Source raw data and
vectors temporary; regenerate to reproduce. No provider inference.

## Nemotron Q8 standard CPU runner result

Run 46820541420 (source b03096a131256733ff4a86920c906614eb9b5ce2) completed
SUCCESS, artifact 15575069896 ZIP SHA256
7e5746af3869a82418a4a4073e19d9689d0348ed4c5dc9b206a327b1410093e5.
Only six aggregate receipt files, exact ZIP/member digests independently
verified on exe.dev; CJK metrics match Harrier baseline exactly at all k.
Runner performed offline replay with private vectors before teardown; vectors
not exported, so external independent vector replay is unavailable.

| k | CJK hits | Nemotron rerank hits | CJK complete | Nemotron complete |
|---|---:|---:|---:|---:|
| 5 | 16 | 14 | 5 | 4 |
| 10 | 18 | 25 | 5 | 5 |
| 20 | 32 | 32 | 5 | 5 |

At k10 gains five cases, loses two, ties25 against CJK. Text bytes61815
vs CJK59838 and Harrier50886. 631 embeddings, 35591 input tokens,16
truncated, sum successful chunk wall897.763s, peak RSS15045864KiB. Four
CPU threads on Intel Xeon6975P-C, 16.46GB total memory; no swap at before/after
snapshots. Original ctx2048/4 slots succeeded despite Harrier context issue;
no rerun needed. Different host, tokenizer, recipe and context settings,
not controlled throughput or quantization comparison.

Decision: complete bounded pilot, no model selection. At k10 Nemotron
adds one gold occurrence over Harrier and one complete package, but both
lose at k5 versus lexical baseline. Shortlist ceiling32/182 dominates
end-to-end recall. Next compare broader candidate discovery and translated
reference, not larger reranker alone. No production changes or merge.
