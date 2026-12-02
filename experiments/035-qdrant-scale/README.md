# Qdrant full-size synthetic scale pilot (#412)

Preregistered #412. Same existing empty single-node Qdrant 1.20.2 lab,
allocated 0.5 vCPU/1 GB RAM/4 GB disk (management reported available
460mCPU/0.89GB RAM/4GB disk). No new cluster, plan change, private data,
model inference, real corpus membership, Neon or production changes.
Seed 412035, NumPy 2.2.6, 128 synthetic Gaussian clusters, normalized
384-dimensional vectors rounded to seven decimal places for wire encoding.
These are *not* USER2 embeddings; measure capacity and mechanics, not
semantic quality. Independent exact NumPy dot-product reference, BLAS one
thread. Qdrant Dot metric, generation keyword index, default HNSW settings.
All 106071 points acknowledged, exact counts and 11 sampled FP32 readbacks
across three stages (some samples overlap). 415 batches, total upload stage
wall time 104.425s, total JSON request bodies 428849489 bytes, no inference
or final optimizer wait included. Raw vector bytes 162925056. No full vector
readback at this scale. Index reached green, 106071 indexed vectors, two
segments; allocator resident metric 96.6MB when green (not full container
RSS or cgroup memory). Actual billing and peak full resource use UNKNOWN.

Six benchmark snapshots (16 queries per arm for each): at 8192, 32768
while optimizing and green, 106071 while optimizing and green, then after
membership delta. Exact top10 set recall 1.0 at all snapshots. Full green
exact median 53.86ms, default median37.77ms, default recall 0.99375.
Do not interpret the green HNSW recall as a universal guarantee.
Delta adds 128 vectors, retires 128 active memberships without removing
those vectors, two calls, 107ms first application, 517788 wire bytes;
identical replay verified, active count106071, physical count106199, all
256 touched vectors byte-exact and payload verified. This is a mutable
synthetic membership test, not atomic production generation publication.
Post-delta query set deliberately includes four retired, four new random,
eight retained points; differs from the earlier clustered noisy queries.
Exact recall1.0 and median61.81ms; default recall0.90, minimum0.10,
median29.21ms. Cannot attribute recall difference solely to the update:
query distribution differs and new points are unclustered. Exact mode is
preferred candidate for initial production qualification at this corpus
size; ANN tuning only if a measured latency requirement warrants it.
No SLA, concurrency, availability, actual USER2 distribution or cost
qualification inferred. No full-corpus real transfer or serving cutover.

Replay: existing authorized empty lab only; use a new private receipt
path, numpy2.2.6, OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1. Run probe.py
stage RECEIPT --target 8192, then benchmark RECEIPT, stage 32768, benchmark,
wait for green and benchmark, stage 106071, benchmark, wait for green and
benchmark, delta RECEIPT, after-delta RECEIPT, retire RECEIPT. Observe each
postcondition; no automatic retry of pending writes. On interruption,
reconcile the recorded pending range and exact collection ownership before
any rerun or deletion. Cleanup verified independently: empty collection
inventory. Result is aggregate receipt, not a backup or source of truth.
