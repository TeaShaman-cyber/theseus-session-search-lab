# Experiment 040: real USER2 refresh cost with vector reuse

Synthetic-only cost smoke for issue #412. It runs the canonical main
EmbeddingService and pinned offline User2Encoder against the same exact Qdrant
generation/reuse path qualified by experiment 039.

The first accepted generation has 130 distinct synthetic texts. The refresh
adds three new exact texts and two duplicate occurrences, so a correct
content-addressed cache must encode exactly three texts and reuse 130.
A replay must make zero embedding requests. The receipt records only counts
and wall-clock times; it contains no texts, vectors, credentials or private
corpus identifiers.

The Qdrant collection is temporary and uniquely named. Pre/post collection
inventories must match exactly. Model files and runtime are independently
validated by User2Encoder before inference.

Runtime note: the live run used the existing pinned USER2 Python 3.12 venv plus
the already-qualified OpenTelemetry API site-packages from the issue #412
telemetry venv. This composes existing verified dependencies without installing
or mutating either environment. The exact observed versions are recorded in
result.json.
