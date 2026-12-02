# RUMBA USER2 context length pilot (031, #390/#395)

Preregistered: https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/390#issuecomment-7343245087.
Same pinned external synthetic RUMBA cohort as 030; deterministic selection of eight dialogues by SHA256 of upstream roster index, independent of labels/results. 112 paired questions, 173 gold session occurrences; 61 single-labelled and 51 multi-labelled questions. 326 sessions in each language, 652 distinct documents, 221 distinct queries. Same strict time cutoff, known dialogue scope, session-level gold; not a new independent holdout or real technical conversation evaluation. No answer text used.

Official USER2 FP32, 384d, same host and model instance, four CPU threads, SDPA, model-specific prefixes and official AutoTokenizer, mean pooling and L2. Query vectors computed once at cap512 and reused. Documents encoded separately at512 and2048, adaptive batches bounded by padded token/attention work; batch composition varies with sequence length. Run 46866664657, source 9e3f13d91584a498e8cce38eb054cc42b1db0c1f, artifact15597225724, ZIP SHA256 03990bd7ae647b059ec55087da7e270989cff97a6aeb511a06ff07cff064b7de. Intel Xeon6975P-C. All artifact members and source verified. Independent exe.dev recomputation of selected cohort and both full-session Snowball BM25 baselines matched every corresponding metric exactly. Eight scalar ranking checks in runner. Raw texts and vectors remain ephemeral; external dense replay needs regeneration.

| Direction | Gold hits k5 512 -> 2048 (of173) | Complete k5 512 -> 2048 (of112) |
|---|---:|---:|
| RU->RU | 122 -> 138 | 67 -> 82 |
| EN->EN | 129 -> 137 | 74 -> 81 |
| RU->EN | 122 -> 135 | 68 -> 80 |
| EN->RU | 129 -> 136 | 74 -> 80 |
| RU Snowball full-session | 133 | 84 |
| EN Snowball full-session | 134 | 85 |

At k5 RU->RU complete gain16/loss1/tie95, EN->EN gain7/loss0, RU->EN gain12/loss0, EN->RU gain7/loss1. RU->RU multi-labelled complete28->35 vs stem30 (51 questions). At k10 RU->RU 94 vs stem93, EN->EN96 vs stem95. These are small descriptive paired differences, not statistical qualification or a claim that longer context universally wins. Equal session caps, not equal source bytes. RU->RU cap2048 returns8986499 original RU bytes at k5 vs stem10178195, about 11.7% less; cap512 returns8564872. Full-session lexical sees all text; even 2048 dense truncates some sessions.

| Resource | 512 | 2048 |
|---|---:|---:|
| Document vectors | 652 | 652 |
| Truncated documents | 573 | 200 |
| Input tokens | 315527 | 885974 |
| Encode seconds | 48.375 | 208.559 |
| Cumulative process peak KiB | 1070164 | 1119508 |

4.31x document encode wall and 2.81x input tokens on same host, order512 then2048. RSS is cumulative process high-water mark, not isolated arm peak. Query encode0.598s,221 vectors, no truncation. No claim about end-to-end search latency, actual billing or production throughput. Model supports larger context but 8192 not tested. No external inference, paid provisioning, production schema or routing change. Next compare window-based full coverage against longer single-vector truncation under matched candidate/source budgets; retain exact identifiers and morphology controls, then real RU/EN technical conversations. No model selection or merge.
