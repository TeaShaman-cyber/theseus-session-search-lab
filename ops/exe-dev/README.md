# Session Search heartbeat on exe.dev

Issue #386. This is a bounded warm-compute pilot, not a change to Neon
scale-to-zero, serving Functions, router timeout, or the database data plane.

- 09:00–19:00 UTC+2 daily, every three minutes; no catch-up outside the window.
- Only the six accepted data compute endpoints, fixed at 0.25 CU.
- Sequential attempts have a nominal aggregate timeout of 204 seconds; the
  service has a 210-second deadline. systemd does not overlap runs, so a
  pathological slow cycle can miss a timer tick.
- Before each query read the current monthly project usage and exact endpoint.
  Stop probing that project at 85 CU-hours, on unknown/invalid usage, or on
  endpoint identity/capacity mismatch. Other shards remain independent.
- Uses the existing exe.dev Neon management proxy and existing
  session_search_serving role. One fixed aggregate SELECT per probe, read-only transaction default,
  verified TLS. Connection data stays in process memory, never logs or Git.
- Report shard, status, usage and client elapsed milliseconds to the user
  service journal. Probe version 2 additionally captures the management API
  endpoint state before connection (a point observation, not an atomic
  cold/warm classification), PostgreSQL postmaster start and reset epochs,
  database-wide blocks read/hit, temporary bytes, deadlocks and sessions,
  and aggregate calls/total/max execution milliseconds for the serving role's
  pinned grouped search and generation browse query families. Statement
  deallocation is retained to flag possible eviction. Only fixed numeric
  counters and validated timestamps are emitted; no SQL text, parameters,
  raw search or transcript data. No new grants, polling or connections.
- Version 2 replaces SELECT 1 with a bounded statistics snapshot, so compare
  elapsed distributions within each probe version rather than treating them
  as identical workloads. A failed snapshot is explicit query_failed/error,
  never a fabricated zero-valued sample; a SQL-stage timeout retains elapsed
  time. The existing 3s SQL / 10s subprocess bounds remain unchanged.
- Counters are cumulative, not per-request traces. Compute interval deltas
  only within matching shard, postmaster and reset epochs, with nondecreasing
  counters and unchanged statement_dealloc for statement counters. A null
  database reset timestamp is unknown reset history; even monotonic deltas
  cannot establish that no hidden reset occurred. Max execution time is an
  epoch maximum, not a delta. Database counters include other workload.
  Statement stats count completed execution, not transport delivery, and
  cannot establish an individual timed-out request's fate. I/O timing is not
  enabled; block reads do not distinguish remote storage from local cache.
  Correlate with Tempo and Neon start_compute operations on demand.
- 10 hours/day at 0.25 CU is 77.5 CU-hours for a 31-day month before idle
  tail and unrelated workloads. API usage may lag; the guard is an operational
  cutoff, not an absolute billing cap. Do not upgrade the Free plan.
- A heartbeat measures a direct SQL connection, not the full search path.
  Keep natural cold-start observation outside the window.
- Following #397, target the three current ChatGPT DATA projects instead of
  the two retired blue targets; DeepSeek, Gemini and xAI are unchanged.
  Rollback assets remain untouched. Reconcile this list after every cutover.

## Install from an accepted exact Git revision

From the repository root on the governed exe.dev VM:

```sh
install -d -m 700 ~/.local/share/theseus-session-search-heartbeat ~/.config/systemd/user
install -m 644 scripts/neon_heartbeat.py ~/.local/share/theseus-session-search-heartbeat/
install -m 644 ops/exe-dev/session-search-heartbeat.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now session-search-heartbeat.timer
systemctl --user list-timers session-search-heartbeat.timer
```

One explicit budget-guarded smoke pass is available via
`python3 scripts/neon_heartbeat.py --smoke`; this overrides only the time
window. The scheduled unit does not use it.

Read back `journalctl --user -u session-search-heartbeat.service` and Neon
compute operations. The next scheduled execution is separate from timer
enablement acceptance.

Stop: `systemctl --user disable --now session-search-heartbeat.timer`;
if running, also stop `session-search-heartbeat.service`. Neon naturally
suspends the compute after inactivity. No credentials or quota settings
need to change.
