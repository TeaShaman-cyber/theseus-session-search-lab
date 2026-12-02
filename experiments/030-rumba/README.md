# RUMBA Russian/English session retrieval (#390/#395)

Primary RU/EN benchmark following owner scope correction; source upstream
ai-forever/RUMBA commit da9cf5baf5ccc43ec098d00df2355e07b2964372, compact
LoCoMo-format paired files from evaluation/data, exact SHA256 in rumba_probe.py.
External synthetic benchmark, not real user histories or independent technical
conversation validation. Source HF release MIT; session evidence IDs D<number>
converted according to upstream flatten_to_hf_jsonl.py. 85 dialogues, 4031
sessions, 36558 utterances, 1543 paired QA. Verified all paired dialogue IDs,
session keys, message IDs and timestamps; one divergent gold label excluded,
154 abstention questions excluded from positive retrieval (their nonempty
labels are not evidence of answer sufficiency). No gold after or at cutoff;
strict timestamp < question date, seven questions have same-time candidate
sessions excluded. All 1388 eligible pairs (785 single-labelled and603 multi-
labelled), 2076 gold session occurrences. Category labels from publisher, not
our adjudication; some single-labelled questions have >1 gold session. No
answer text used in retrieval. Same dialogue known, not global discovery.
Session timestamps only for cutoff, not embedded. Original RU source byte
cost counts whole returned session texts (without metadata), not actual tokens
or network transport. Results measure session discovery, not message-level
recall, reasoning or answer accuracy. Median RU session 4549 characters,
p90 13714, maximum223774; full session retrieval itself can be costly.

Preregistration: https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/390#issuecomment-7342420978.
SQLite BM25 on entire session strings, using Session Search fts_tokens for
query OR, not native message-level Recall/reranker. Only pre-cutoff sessions
indexed, so future documents do not affect IDF. Four language directions,
paired-query reference fusion uses aligned publisher questions in both
languages, fixed RRF(60+rank); not real translator invocation. Full paired
cohort, no tuning. Repeat lexical run matched every metric exactly (elapsed
wall excluded).

| Query -> corpus | Gold hits k5 /2076 | Complete k5 /1388 |
|---|---:|---:|
| RU -> RU | 1556 | 987 |
| EN -> EN | 1639 | 1046 |
| RU -> EN | 72 | 54 |
| EN -> RU | 197 | 121 |
| RU+EN query -> RU | 1147 | 716 |
| RU+EN query -> EN | 1616 | 1028 |

## Supplementary morphology diagnostic

Preregistered after literal baseline, before stemming results:
https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/390#issuecomment-7342717692.
Snowballstemmer 3.0.1, casefold then same fts_tokens, stem all query/document
terms, compare monolingual only, original source returned. Literal and stem
ranking separately; fixed RRF of both. No production changes. Literal arm
matches previous metrics in all strata/caps exactly. Not yet a held-out
model-selection or technical identifier preservation test.

| Arm | Hits k5 | Complete k5 | RU original text bytes k5 |
|---|---:|---:|---:|
| RU literal | 1556 | 987 | 128414175 |
| RU stem | 1713 | 1106 | 130285458 |
| RU fused | 1631 | 1041 | 136801726 |
| EN literal | 1639 | 1046 | 132776880 |
| EN stem | 1702 | 1089 | 133577407 |
| EN fused | 1661 | 1061 | 135600089 |

Russian morphology helps this external synthetic task. It may affect technical
identifiers, so no production promotion and no conclusion for real mixed code
and logs. Full result by k and category scope/temporality in JSON receipts.

## Model arms

E5-small official INT8 ONNX, 384d, query:/passage:; USER2-small official
FP32 ModernBERT, 384d, search_query:/search_document:. Both mean pool/L2,
512-token cap, CPU only, four threads, full sessions truncated before
embedding. Different models/tokenizers/quantization/hardware; this is a
recipe comparison, not a pure model-size ablation. Lexical sees whole
sessions, dense truncates: note before interpreting relative quality.
E5 run 46861503889 source dabb00bab38bf52c42a2b5a31374bc62fa7b43fd.
Initial USER2 failed tokenizer parity guard (no result accepted); official
AutoTokenizer path corrected in 887f7d34e4b2ba2133ee5b0dbb4630e8224b1464;
retry only USER2 run 46862397740 succeeded. No raw text/vectors exported,
only aggregate receipts. E5 job subsequently completed SUCCESS; parent matrix run failed only due to
initial USER2 tokenizer guard.

### USER2-small result

Run 46862397740 source 887f7d34e4b2ba2133ee5b0dbb4630e8224b1464; artifact
15595830248, ZIP SHA256
4192067b674a3ab2f58154b90074512e10ada0431d3f0abf12d06d95c4e62c1d.
Exact ZIP/member hashes verified on exe.dev; result cohort/source digest
matches lexical exactly. 8046 unique session texts and2635 distinct query
texts,10681 vectors,384d,3876506 input tokens,6721 truncated inputs,
573.861s encoding wall, peak1363644KiB. Four CPU threads, FP32 official
model, official AutoTokenizer with model-specific prefixes and special tokens.
Independent scalar ranking of first46 candidates on runner; external replay
requires regeneration because vectors remain ephemeral.

| Query -> corpus | Gold hits k5 /2076 | Complete k5 /1388 |
|---|---:|---:|
| RU -> RU | 1516 | 910 |
| EN -> EN | 1557 | 941 |
| RU -> EN | 1501 | 905 |
| EN -> RU | 1498 | 890 |
| paired query -> RU | 1513 | 906 |
| paired query -> EN | 1544 | 936 |

USER2 vastly improves cross-language retrieval over literal BM25, but
monolingual stemmed BM25 wins at k5. RU->RU USER2 uses88581759 original
source text bytes vs Russian stem130285458 (same session cap, different
actual byte use; not a matched byte-budget comparison). The lexical arm
sees entire sessions, dense arm truncated to512 tokens; do not conclude
model superiority or infer long-context USER2 performance. No real mixed
technical dialogue evaluation yet.

Replay in isolated mode0700 RUMBA_SCRATCH: download exact two pinned files;
run rumba_probe.py lexical, or stemming_probe.py with snowballstemmer==3.0.1.
For dense model setup see .github/workflows/rumba-bilingual.yml. No inference
provider or paid resource provisioning. Local scratch temporary, no private
chat data. No production schema or routing change.

### E5-small result (030 completed)

Run 46861503889, successful E5 job 143391702491, source
dabb00bab38bf52c42a2b5a31374bc62fa7b43fd, artifact 15595209914 ZIP SHA256
969406264edbfac2689b8c8809b335061763cb749a4874fd6b0335d43ff88638.
Exact ZIP/member digests and cohort/source identity verified. 10681 vectors,
384 dimensions, 3870685 input tokens, 6686 truncated, 1190.57s encode,
peak1859336KiB. First46 candidates scalar ranking audit on runner.

| Direction | Gold hits k5 | Complete k5 |
|---|---:|---:|
| RU->RU | 1572 | 962 |
| EN->EN | 1595 | 977 |
| RU->EN | 1387 | 828 |
| EN->RU | 1434 | 867 |

USER2 leads both cross-language directions; E5 leads USER2 monolingually,
while stemmed full-session BM25 leads both. Different hardware and precision;
observed encode times not a controlled throughput benchmark. Both dense
recipes truncate to512, lexical sees whole sessions. No model selection,
no real technical dialogue qualification. External vector replay requires
regeneration; no raw data/vector publication. Next controlled context-length
pilot on a deterministic dialogue subset, with same-host paired baseline.
