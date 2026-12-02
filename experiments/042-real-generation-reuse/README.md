# Experiment 042: retained accepted generations, local-only USER2 refresh

Issue #412 requires cross-generation embedding reuse to be checked against real
retained accepted generations when available, while keeping private corpus data
local.

This probe compares two already-verified retained Session Search projections.
It uses capture_generation from main, so accepted membership and projection
consistency are verified before semantic identities are computed. It prints and
persists no source text and no vectors.

Only content keys absent from the older accepted generation are encoded with the
pinned offline USER2 runtime. No Qdrant, Azure, Grafana, Neon, or other network
data plane receives private corpus text or vectors. The durable result contains only aggregate counts, timing and byte totals.
Corpus-derived generation/content/accepted-set hashes and vector-roster digests
remain private ephemeral evidence and are not committed or published.

The source projection copies are disposable experiment inputs; the canonical
retained evidence archives are not modified.

## Observed result

Retained accepted set A captured 194,092 eligible occurrences and
99,917 distinct exact UTF-8 contents. Retained accepted set B captured
205,810 eligible occurrences and 106,070 distinct contents.

All 99,917 distinct contents from A are present in B. B adds 6,153 distinct
contents and removes zero. Therefore 94.1991137928% of B's distinct embedding
inputs are reusable and only 5.8008862072% require inference.

The pinned offline USER2 encoder processed exactly those 6,153 new contents in
770 bounded requests. Encoding took 1,244.369 seconds after a 7.4 second model
load, at 4.945 texts/s, over 6,707,434 UTF-8 input bytes. No source text or
vectors were persisted. No corpus-derived or vector digest is recorded in result.json.

This is a measured refresh cost for the changed real retained corpus, not a
measured full-rebuild runtime. A full-rebuild runtime inferred from simple text
count would be only an approximation because sequence lengths differ.
