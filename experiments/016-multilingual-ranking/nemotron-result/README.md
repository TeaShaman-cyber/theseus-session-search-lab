# Nemotron 3.5 Embed 8B diagnostic (#390)

Research only: same frozen 36 synthetic documents and 18 queries as the
previous cloud embedding comparison. Three requests via OpenRouter's exact
free model route, two passage batches and one query batch, no paid fallback.
The gateway returned the normalized model name without the free suffix;
each response independently reports zero cost and provider Nvidia.
The input_type is sent explicitly; upstream interpretation is not independently
observable. Original protocol and recovery commits are in source.txt.
The first request's latency was not durably recorded; it was not reissued.

| Model | Gold IDs at 3 /32 | At 5 /32 | At 8 /32 |
|---|---:|---:|---:|
| MiniLM | 12 | 18 | 22 |
| E5-small | 11 | 15 | 20 |
| BGE-M3 | 22 | 27 | 29 |
| Qwen3 0.6B | 18 | 26 | 30 |
| Nemotron 8B | 28 | 31 | 32 |

At k=3/5/8 Nemotron completes 12/15/16 of 16 engineering packets.
At k=5 paired against BGE-M3: five gains, one loss, ten ties, net four
required IDs; RU 16/16, EN 15/16. The exact control is first; the absent
control still produces eight irrelevant hits. At k=3 source text is 3542
bytes vs 5857 for BGE-M3 at k=5 (different returned candidate counts).
847 reported input tokens, 54 vectors of 4096 dimensions, three zero-cost
receipts; first latency unknown. No private data, production mutation,
ANN test, threshold tuning or downstream decision-accuracy claim.
The fixture is small and previously used; this is not a held-out qualification.
A larger held-out evidence/contradiction set and downstream comparison remain
necessary before selecting a model or vector architecture.

Replay from repository root:
- python3 -B experiments/016-multilingual-ranking/nemotron_probe.py verify experiments/016-multilingual-ranking/nemotron-result
- python3 -B experiments/016-multilingual-ranking/nemotron_audit.py
- python3 -B -m unittest discover -s tests -p test_nemotron_probe.py

See audit.json and SHA256SUMS. The independent audit normalizes and ranks
the raw archived vectors and checks the gold set counts, without inference.
