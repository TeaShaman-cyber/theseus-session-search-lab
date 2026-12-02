# USER2 -> Qdrant generation membership pilot (#412)

Purpose: qualify the existing Qdrant data plane as a shared derived vector
index, not a second source corpus. No private inputs, new cluster, model
change, paid plan, Neon mutation or production activation.

Fixture: existing frozen synthetic experiment016 receipt, SHA256
4cb0022b929d35ec13ae0dd6c86d66c7e7fe850270332b2205ee78d257739f77,
36 documents and 18 queries. Model: exact pinned local USER2 FP32/384d
adapter from main fdbd3a91ef28feee9c01c9e621e2a05884158a11. Qdrant
1.20.2 via existing governed exe.dev integration. Dot product with normalized
vectors preserves raw FP32 rather than requesting cosine renormalization.

Method: independent SQLite in-memory exact dot-product baseline. First
18 texts in g1; then 18 new texts, 17 retained from g1, one no longer
eligible for g2. Retain all 36 vectors; change generation membership via
payload-only updates; add one synthetic duplicate occurrence to an existing
point and repeat the same update. g1 remains queryable. Point IDs derive
from recipe and exact text digest; payload contains only synthetic source
identities. No source text sent to Qdrant. This tests a small membership
projection, not the production generation/occurrence authority or a
cross-generation transactional refresh protocol.

First attempt: initial 18 vector writes and byte readbacks succeeded;
filtered count rejected HTTP 400. Diagnostic repeat showed explicit
keyword index required for generations. Both disposable collections
removed, empty readback. Corrected by creating the keyword payload index
before filtered reads (no relaxation of cluster strict mode). Third
attempt passed. Exact vector bytes and payloads independently read back;
36 total vectors, g1=18, g2=35, 17 retained vectors, duplicate requires
zero new vectors, removed g2 membership does not delete retained g1.
108 top-five set comparisons across g1/g2/g1-after and exact/default query
all matched local exact baseline, max absolute score error 1.371e-7.
Ordering checked nonincreasing by returned score; not tie-order equivalence.
Cloud median HTTP query latency ~34ms exact/~35ms default; local in-memory
Python dot ~0.6–1.2ms at this tiny size. No inference included in query
latency. Default search at 36 points does not establish ANN recall at scale.
No claim Qdrant is faster than SQLite or that actual billing is zero.
Synthetic pilot collection deleted and empty cluster independently verified.

Replay from repository root with existing pinned model runtime, verified
qdrant integration and explicit authorization to create a disposable test
collection on an empty research cluster:

    PYTHONPATH=. python experiments/034-qdrant-user2/probe.py "$MODEL"

Probe refuses a nonempty cluster, uses a fixed test collection, bounded
requests, no automatic retries, and deletes only its created collection.
For ambiguous creation or deletion failure, independently inspect before
any rerun. Result.json is an aggregate synthetic receipt, not a backup.

Next: content-keyed reusable cache and current-generation membership;
compare realistic scale, batching, recovery and independent backup cost
before selecting serving storage. Azure/Google compute may use the same
index only after transport/recipe acceptance. No private-corpus permission.
