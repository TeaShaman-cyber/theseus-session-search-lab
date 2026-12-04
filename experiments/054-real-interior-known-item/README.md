# 054 — literal known-item retrieval outside the truncated head (#390)

Preregistered after 053 and frozen before inference at 3018567d1249de072f5b34853f32988cfeae6708. Same deterministic 053 retained projection and closed candidate construction; aggregate roster parity (66 texts,132766 UTF8 bytes,14 over512 tokens), fresh 66 occurrence readbacks. Not an independent cohort. For each of 14 long sources take a 24-body-token original text excerpt centered in retained head and another centered in omitted suffix (entirely outside first505 body tokens). Tokenizer offsets and IDs match; verify unique casefolded substring across pool and within source, no omitted excerpt in retained head. 28 queries, no exclusions; head7 RU/2 EN/5 mixed, omitted9 RU/1 EN/4 mixed. Literal excerpts may clip lexical words. Not paraphrases, independently judged relevance, natural multilingual recall, or middle-only decisions. All complete arms reconstruct token streams and contain all 28 target spans within a window. 112 scalar rank audits. No target ties observed. Source SHA unchanged, lock released.

| Arm | Omitted Top1 | Omitted Top5 | Omitted Top10 | Omitted 16KiB prefix | Head Top5 |
|---|---:|---:|---:|---:|---:|
| BM25 OR | 14 | 14 | 14 | 14 | 14 |
| BM25 AND | 12 | 12 | 12 | 12 | 7 |
| head512 | 6 | 7 | 9 | 8 | 10 |
| 256/32 | 10 | 12 | 13 | 11 | 11 |
| 512/32 | 9 | 13 | 13 | 12 | 10 |
| 1024/64 | 7 | 11 | 11 | 11 | 10 |

Each position stratum n14. 512/32 gains six omitted Top5 hits and four omitted 16KiB hits, zero losses versus head512, head Top5 flags identical. At omitted Top1 four gains/one loss. 256/32 leads dense Top1 overall20/28 vs512/32 17/28, but lost two natural observed-reply Top1 in 053. Full BM25 OR wins this exact-excerpt task; not proof that lexical retrieval wins paraphrases. Strict AND missed nine literal targets; post-hoc per-term audit replay showed eight with only missing edge terms and observed clipped word edge, one with missing interior term. Not a general diagnosis of all lexical misses. No changing query construction or scoring after seeing results. Byte budgets are strict ranked prefixes of original UTF8 texts, not token or metadata-inclusive budgets. Timings fixed order, shared VM; only local model encoding, not full search latency.

Reproduce with the same environment and reader as 053: `python probe.py CORPUS MODEL`; optional separate `python audit_lexical.py CORPUS MODEL`. Only aggregate receipts committed. No external inference, data export or production changes.

Disposition: retain 512/32 as balanced development candidate (natural proxy parity, improved omitted exact-item recall, complete coverage). Retain 256/32 for separate fine-grained known-item research, 1024/64 for lower vector-count cost comparison; no deployment/default promotion or general winner. Independent natural source-linked interior evidence/paraphrase benchmark still required. Preserve independent full-text lexical route and per-route provenance; exact substring/OR controls remain important, and dense candidate ranking is not adjudication.
