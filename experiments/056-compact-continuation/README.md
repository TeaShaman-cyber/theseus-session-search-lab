# 056 — compact local continuation (#466)

Preregistered in #466, frozen measurement source d6c6d897cfebed77265dd83cc73e78466820f4f0, current accepted reader a5240504af46ca7ecabfce84496b3f765a822adc. Reuse 055 capture/page planning, existing semantic byte witness and session_read. Single natural question from frozen 053/055 closed pool of 66 real texts; local exact grouped 512/32 ranking, first 50 candidates. Not a new relevance cohort or production Qdrant integration.

Compact snapshot contains route, query digest, binding to DB bytes and complete accepted ledger identities, ordered groups without source text, complete captured occurrence references, text length/hash, exact group bytes/hash, page starts/ends and budgets. It does not duplicate raw query, original text or vectors. Capture still reads full groups to plan exact page boundaries. The same-owner research scratch is mode0700, file0600, atomic no-overwrite publication, digest/readback, bounded canonical JSON, fixed logical TTL900s from creation, not renewed. Not authorization, hostile-writer protection, a shared snapshot store or a production retention policy. Reference metadata/digests remain private. Cleanup at experiment completion, not a guarantee of expiry-time physical removal after a process crash. Existing cooperative writer lock governs capture and continuation. A missing/mismatched byte witness fails closed (including physical-only change with same logical generation); no stale cursor reranking. Source freshness is not upgraded. Direct source reader checks representative identity, text length/hash and full group serialization, retains captured occurrences. Oversized next group yields explicit block and a representative reference, no skipped candidate or false exhaustion. Actual direct source browsing retains its own limits; cursor has no authority to read a source outside its existing permission boundary.

## Measurement

| Metric | Value |
|---|---:|
| Full group serialized snapshot | 130641 B |
| Compact file | 23536 B |
| Reduction | 81.98% |
| Groups/pages | 50/12 |
| Independent interpreter calls (incl first-page replay) | 13 |
| Median process wall per page | 1.152146 s |
| Median byte witness | 1.008912 s |
| Median locked non-witness time | 0.003403 s |
| Witness share of aggregate locked time | 99.64% |

All pages exactly equal to 055 reference excluding cursor identity, all 50 groups reconstructed, first page replay exact, source unchanged, lock released, snapshot removed. 66 source occurrence readbacks at capture. Zero retrieval backend, model inference or reranking calls during continuation; local disk/source readback is still necessary. 16KiB serialized group array/5 groups/256 occurrences per page, outer envelope excluded. Full-group size is a comparison serialization with same common metadata, not an actual deployed full snapshot service. Fixed local VM measurements, no inference latency SLA or cross-host claim. Rechecking full byte identity dominates page latency; do not replace it with a weak metadata-only check. Next candidate: verify whether already accepted immutable generation artifacts can support verified bounded source reading without hashing whole mutable SQLite projection each page; compare full snapshot vs compact with safe generation binding. No extra permanent copy of private messages or new service justified yet.

## Verification and reproduction

Four focused pure compact tests. Separate synthetic actual-reader checks: duplicate occurrences and replay, TTL before readback, oversized group and direct source reference, WAL/journal/shm refusal, same-membership ledger drift, physical-only DB drift, semantic DB drift; fixture and lock removed. No real corpus changes. Existing source-reader current QA is distinct from archived research branch QA. Run with pinned offline USER2 environment and current recorded reader plus OTel on PYTHONPATH as in 053/055. `python experiments/056-compact-continuation/measure.py CORPUS MODEL` from current reader checkout (use absolute script path); synthetic `check_source.py` also needs current reader tests on PYTHONPATH. Pure tests via repo unittest. Private subprocess data stay in parent pipes, only aggregate metrics written outside disposable snapshot. No production changes, default or deployment.
