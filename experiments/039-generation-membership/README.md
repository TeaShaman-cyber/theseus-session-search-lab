# Experiment 039: live whole-generation Qdrant membership

Synthetic-only provider smoke for issue #412, run against the existing
theseus-vector-lab Qdrant Cloud integration. The source under test is the
canonical main commit recorded in result.json.

The experiment creates one uniquely named temporary collection, provisions
the already-qualified 384d Dot layout plus a keyword generations payload
index, and drives the production QdrantIndex plus
semantic_generation.qualify_generation code.

The first accepted generation contains 130 distinct synthetic texts so the
Qdrant membership readback must paginate beyond the 128-point application
page bound. A second accepted artifact adds three new exact texts and two
duplicate occurrences. The expected work is three new encodings plus reuse
of all 130 existing vectors. A replay must encode nothing.

No real corpus text, IDs, embeddings, credentials or private receipts are
written to this directory. The experiment requires the provider-injected
qdrant.int.exe.xyz route. Cleanup is fail-closed: the pre-run collection
inventory is captured, the experiment deletes only its owned collection, and
the final inventory must exactly equal the initial inventory.
