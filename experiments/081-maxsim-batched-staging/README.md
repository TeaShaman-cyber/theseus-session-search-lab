# #540 — bounded production stage_batch against real local Qdrant

Uses the implementation in this branch, not the research batch_stage prototype.
All documents, vectors and ledger records in this experiment are synthetic.
No cloud endpoint, external network, private corpus, new credentials or new paid
resources. The local Qdrant 1.20.2 image is pre-existing. The client image is the
existing USER2 runtime; mount the branch's session_search and tests read-only.

From repo root, on an authorized disposable test runtime with these images:

```sh
set -eu
name=ss540-local-batch-integration
# Use a unique container name; never stop a pre-existing container.
docker run --rm -d --name "$name" --network none --cpus=0.5 \
  --memory=768m --memory-swap=768m --pids-limit=128 \
  --tmpfs /qdrant/storage:rw,size=256m \
  --tmpfs /qdrant/snapshots:rw,size=32m qdrant/qdrant:v1.20.2
trap 'docker stop --time 3 "$name" >/dev/null 2>&1 || true' EXIT
timeout 90s docker run --rm --network "container:$name" --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m,mode=1777 \
  --memory=1024m --memory-swap=1024m --cpus=1.5 --pids-limit=64 \
  -e PYTHONPATH=/app:/tests -e PYTHONDONTWRITEBYTECODE=1 \
  --mount "type=bind,src=$PWD/session_search,dst=/app/session_search,readonly" \
  --mount "type=bind,src=$PWD/tests,dst=/tests,readonly" \
  --mount "type=bind,src=$PWD/experiments/081-maxsim-batched-staging/probe.py,dst=/probe.py,readonly" \
  --entrypoint python session-search-user2:job-d729250 /probe.py
```

64 synthetic documents, 32 reused/32 inserted; 258 vs 8 HTTP calls,
0.2475 vs 0.0797 seconds observed locally, exact final point parity,
96 reads and 32 writes in both modes. Actual JSON body bytes
2035991 vs 1956341 (excludes headers/TLS). 256-window batch including
170-window document passed; largest response 1202629 bytes, request body
total 2059597 bytes. Canonical run_job with explicit local source + real local
Qdrant + synthetic MemoryLedger produced identical complete immutable records
to the fake provider, one encode/two reused, writer released, no READY.
Local timing is not a WAN or cloud capacity guarantee. Synthetic vectors
are not a model throughput benchmark. Real database checkpoint/claim
authority remains tested by the existing ledger and integration suites.
Container removed and absence verified after actual run.
