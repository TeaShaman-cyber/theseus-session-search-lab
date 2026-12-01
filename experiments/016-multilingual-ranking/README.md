# Multilingual ranking CPU pilot (#390)

Research only. Same model families as the local Hindsight multilingual
stack, quantized AVX2 ONNX artifacts at exact public Apache-2.0 revisions
in ranking_probe.py. Not equivalent to the historical Torch runtime.

Pre-inference frozen fixture: 36 synthetic source messages, eight
matched EN/RU query pairs, two exact source IDs required per pair, one
exact lexical control and one absent-topic control. Every document is
an accepted synthetic capture and has a verified message-source link.
No real history. No serving/index migration.

Compare actual current local flat strict and recall, dense cosine
(mean-pool masked token output, L2 normalized), fixed RRF(60) on top-8
lexical recall+dense, and mMARCO cross encoder on lexical-only and
hybrid pools. Same top-8 returned candidate budget; report k=1,3,5,8,
required evidence recall, complete packets, irrelevant rows, reciprocal
rank and serialized source-text bytes. No tuned threshold, no evidence
promotion. Quantify absent-control noise separately: no score means
authority or absence. Historical experiment 003 reruns unchanged as
baseline control, not a neural comparison. The common corpus isolates
message retrieval and does not model multi-message session cap effects,
ANN scale, deduplication, or production federated routing. English
documents intentionally exercise cross-language retrieval.

CPU runner opt-in by exact branch+commit marker. No hosted model API,
private text or durable weights. Dependencies reuse the hash-locked
Python 3.12 closure from Dreaming Worker main 723c085ab382b1a3a7697ab5815f63c209286e77.
Full scores retained for offline rank replay; timing is measured, not
a deterministic golden result. No agent answer accuracy measured.

Run tests: python -B -m unittest discover -s tests -p test_multilingual_ranking_cpu.py
Run replay: python -B experiments/016-multilingual-ranking/ranking_probe.py verify RECEIPT
