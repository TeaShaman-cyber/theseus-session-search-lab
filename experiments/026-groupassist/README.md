# External conversation retrieval pilot: GroupAssistBench (#395)

Source: Tencent GroupAssistBench, https://huggingface.co/datasets/tencent/GroupAssistBench
revision a2f96cdc11087b4f8c18a2ebb2cab76f3ab77e4e; paper
https://arxiv.org/abs/2611.04867; source documentation
https://github.com/Tencent/GroupAssistBench. Dataset CC BY-NC 4.0, used
here for noncommercial research only. Released pseudonymized, rewritten
human group-chat histories, not synthetic from scratch. Original Chinese;
English machine-translated reference is position/turn aligned in all 50 groups,
not independently collected bilingual speech. 80,299 messages / 2,395 tasks;
1,374 L1 memory-recall tasks. L2 use-of-memory rubrics are out of scope.

Preregistered sample: https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/395#issuecomment-7335746420.
Exact downloaded source hashes pinned in groupassist_probe.py and result.json;
four match publisher manifest. Strict turn < cutoff, not array index. Excluded
20 L1 cutoff/scope disagreements and 111 cases with empty, ambiguous, missing
or nonliteral evidence anchors. 1,243 remaining exact-span cases; deterministic
six per difficulty/origin cell by SHA256(iid) ascending, two available in
rare D3-native cell, 32 queries / 21 groups. Gold is the publisher's anchored
message identities, not independently re-adjudicated by us. No future messages
indexed. Histories 139–2,555 source messages, 24,270 prefix occurrences total.

All processing local on governed exe.dev. The published dataset has upstream
pseudonymization but residual personal information cannot be ruled out. Omit
speaker/profile metadata and locally mask obvious contact-like patterns, not
claim complete anonymization. Masking changed 57 message occurrences across
prefixes, no queries or gold messages. No raw texts, identifiers, per-case
outputs, vectors or profiles in Git; aggregate-only receipt, source hashes and
code. No translation or inference provider call, resource provisioning or
production change. Temporary corpus per question, generic projected roles,
source identities by position. Native ingest/verify and selected-message
readback verify masked local projection (not authentication of real claims).

Known group scope, top5 exact-text groups. Native grouped scoped recall with
candidate budget15 uses internal scoped per-session cap5. Diagnostic SQLite
BM25 variants both rank top15 occurrences then group to five texts; identical
ranking and query OR, different tokenization (existing native fts_tokens versus
Han character bigrams plus non-Han words). No model, no tuned weights. Native
vs diagnostic BM25 differs in candidate selection/reranking; paired BM25 arms
isolate tokenization. No independent model planner, context expansion, answer
accuracy, remote latency or actual multilingual retrieval measured. Only
Chinese query/document arm measured; English reference alignment verified.

| Arm | Found gold occurrences /182 | Complete /32 | Zero gold hits /32 |
|---|---:|---:|---:|
| native scoped recall | 6 | 0 | 29 |
| Unicode-token BM25 | 6 | 0 | 29 |
| CJK bigram BM25 | 16 | 5 | 21 |

Four queries require >5 distinct evidence groups; oracle top5 ceiling is
81 of 182 gold occurrences and 28/32 complete. Report raw counts and ceiling
without claiming all queries can fit the cap. This small stratified pilot is
not a population estimate; D3-native two queries account for 76 gold IDs.
CJK tokenization improves measured candidate retrieval, but quality remains
poor, particularly natural queries. Next evaluate larger budgets and compact
multilingual local embeddings, group/session navigation and evidence selection
with same source cutoff and labels; compare translated reference separately.
No production tokenizer decision. RUMBA is a separate synthetic bilingual
benchmark; REALTALK privacy and derivative license require separate review.

Replay: download six exact pinned files into a mode0700 scratch directory
from the source revision, then set GROUPASSIST_SCRATCH to that directory and
run `python3 -B experiments/026-groupassist/groupassist_probe.py`. Output only
aggregate metrics. Do not copy raw data into repository; retire scratch after
verification. Repeated aggregate comparison passed with unchanged retrieval
metrics. Unit tests use only tiny artificial examples to validate mechanics,
not as evaluation data.
