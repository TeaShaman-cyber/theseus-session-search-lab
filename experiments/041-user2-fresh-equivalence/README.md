# Experiment 041: incremental vs clean fresh USER2 equivalence

Synthetic-only acceptance experiment for issue #412.

Two temporary exact Qdrant collections receive the same current accepted
generation through different paths. The incremental arm first stages 130
texts and then refreshes with three new exact texts plus two duplicate
occurrences. The fresh arm builds the resulting 133-text generation from an
empty vector store.

Acceptance requires identical deterministic generation identity, exact
133-point membership, and equivalent exact top-10 results for eight synthetic
queries. Score maps must agree within 1e-6; canonical score/text-hash ranking
must match. The script records no query text, document text, vectors,
credentials or private corpus identifiers in result.json.

Both owned collections are deleted in a finally block and the complete Qdrant
collection inventory must return to its pre-run value.
