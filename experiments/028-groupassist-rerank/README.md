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

## Nemotron

Original research run 46820541420 (source b03096a131256733ff4a86920c906614eb9b5ce2)
uses standard CPU runner and original context2048. Only aggregate artifact
allowed; raw scratch removed by runner trap. Status/result tracked in #390.
No production changes or merge. No model selection from this pilot.
