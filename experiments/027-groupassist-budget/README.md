# External GroupAssistBench retrieval: budget and local E5 (#395/#390)

Research only, same exact 026 sample (32 questions, 182 source-position gold
occurrences, 21 real group histories, strict turn cutoff). Source Tencent
GroupAssistBench CC BY-NC 4.0, pinned source files in 026 and result.json.
Only Chinese original measured. English reference still not evaluated.
No external inference or raw dataset/vectors in Git. Same local contact-pattern
mask and omitted speaker metadata as 026; not complete anonymization.
Preregistration: https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/395#issuecomment-7335885078.

Four final distinct-text caps k=5/10/20/50; each diagnostic arm selects at
most min(300,3k) ranked occurrences before grouping. Native scoped recall
also has its existing per-session cap k, so actual intermediate candidate
counts can differ. Oracle ceiling ignores candidate retrieval and permits
all gold occurrences of a selected text; not a reachable performance claim.
Fixed reciprocal-rank fusion (60+rank) combines CJK and dense rankings,
post-hoc diagnostic, no tuned weight, equal final cap, not equal compute.
Text bytes count only returned distinct texts, not actual context tokens or
serialized transport. All 32 cases processed, no exclusion after retrieval.

| k | native hits | CJK hits | E5 hits | RRF hits | oracle ceiling |
|---|---:|---:|---:|---:|---:|
| 5 | 6 | 16 | 7 | 14 | 81 |
| 10 | 11 | 18 | 14 | 24 | 99 |
| 20 | 18 | 32 | 29 | 37 | 129 |
| 50 | 18 | 56 | 56 | 59 | 176 |

E5 and CJK top50 each recover 56 of182, E5 uses154302 text bytes vs338984.
RRF top20 complete7/32 vs CJK5 and E5 4; RRF top5 complete3 vs CJK5.
At top20 RRF gains on 4 cases and loses on2 vs CJK; not universally better.
Small stratified pilot; two D3-native cases contain76 gold occurrences.
No model selection, no answer quality, scope resolution or historical
qualification for our private conversations.

Local intfloat/multilingual-e5-small official MIT ONNX INT8 AVX512-VNNI
revision 614241f622f53c4eeff9890bdc4f31cfecc418b3; model/tokenizer hashes in
budget_probe.py. CPU only, two threads, explicit query:/passage: prefixes,
512-token truncation, attention-mask mean pooling and L2, float32 storage,
float64 dot product ranking. Encode each unique masked passage once;
occurrences remain distinct by original position. 18795 documents +32
queries =18827 vectors,384 dimensions. 418 inputs truncated. 208.804s
sum of six successful encoding blocks, not total elapsed including setup,
failed attempt or smoke. Peak successful process RSS1261740KiB; one final
batch32 attempt exited137, cause unconfirmed (memory pressure suspected).
Verified prior 18000 vectors before reducing final batch size to4. No silent
partial success. Independent scalar vs vector ranking on first case1132
positions; full-vector shape, finite/norm, contiguous roster and digest
checks on every chunk. Offline dense replay reproduced original metrics;
lexical k5 agrees exactly with 026. No raw vectors retained; regeneration
required for future independent replay, numerical variation possible.

Replay in isolated mode0700 scratch: retrieve six exact dataset files as
specified in 026; fetch `onnx/model_qint8_avx512_vnni.onnx` as model/model.onnx
and `onnx/tokenizer.json` as model/tokenizer.json from pinned model revision.
Install observed dependency versions in separate venv. Set GROUPASSIST_SCRATCH
and run budget_probe.py lexical, then encode START END for exact six ranges
in result.json, then dense. Each chunk writes private vectors/receipt only
into scratch; no raw output. Retire scratch after verified aggregate archive.
Requirements file records the installed environment, not a fully hash-locked
supply chain. Test fixtures cover mechanics only. Production unchanged.

Next evaluate stronger local embedding arm (Harrier/Nemotron) on same sample,
and translated English corpus as separate arm; examine token truncation and
higher-context evidence selection, not unconditional fusion. No production
promotion or new infrastructure warranted from this result alone.
