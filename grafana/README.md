# Session Search — Grafana dashboards as code

**Owner:** this repository. **Issue:** [#109](https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/109). Grafana Cloud is the shared observability runtime; the machine running `gcx` is not the owner of this service's configuration.

## Candidate dashboard (read-only Git capture)

`dashboards.v0alpha1.dashboard.grafana.app/session-search-candidate.json` is the original live nine-panel **Session Search — candidate canary** dashboard, captured through official `gcx resources pull dashboards/session-search-candidate` on 2026-11-01. The `spec` and UID (`metadata.name`) are unchanged. Only deployment-bound `metadata.namespace` and generated `metadata.annotations` were removed to avoid publishing account-specific metadata.

Panels 1–5: Prometheus/Mimir cumulative snapshots and provenance. Panels 6–9: Tempo/TraceQL window event counts and latency p50/p95. They are **not** interchangeable metrics, especially with low event counts and serverless resets.

**Important:** both Mimir and Tempo queries are intentionally filtered to the original `candidate` environment. Recent named integration canaries can therefore produce data while these panels appear empty. Changing filters, broadening environment scope, alerting, or applying this dashboard to live Grafana are separate reviewed changes under #109. Never silently mix candidate and production monitoring.

## First response: read-only observability for live Session Search

**Use this before rediscovering the Neon router/shard deployment graph.** Grafana Cloud is already instrumented for Session Search; start with the existing `session-search-candidate` dashboard and its Mimir/Tempo datasources. Its saved `candidate` filter may hide other live environments; on 2026-11-06 the observed router telemetry was labeled `issue137-candidate`. Discover the **current** labels instead of assuming that label remains valid.

1. **Mimir / Prometheus:** inspect `session_search_requests_total` and `session_search_shard_dispatches_total`. For sparse serverless samples, a bounded, read-only query such as `sum by (deployment_environment_name,service_version,provider,shard_id) (last_over_time(session_search_shard_dispatches_total[1h]))` is a *snapshot*, not a one-hour event count. An empty instant vector is not proof that ingestion is broken.
2. **Tempo:** search traces for `resource.service.name = "session-search-router"`, then inspect `session_search.shard_dispatch` spans. They expose `session_search.provider`, `session_search.shard_id`, `session_search.generation_id`, `resource.service.version` and `resource.deployment.environment.name` as read-only request evidence. On 2026-11-06, all four traced generation prefixes matched independently queried Neon `READY+ACTIVE` pointers; see [#166 checkpoint](https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/166#issuecomment-6682807064).
3. **Verification boundary:** telemetry shows **observed** router-to-shard behavior and generation provenance, but intentionally does **not** expose HTTPS endpoint URLs, auth secrets or a definitive copy of `SESSION_SEARCH_CATALOG`. Correlate it with the *currently registered* Arcade router, Neon Function deployment/branch identities and Neon SQL before claiming exact topology or rollback readiness. Do not derive live config from old issue snapshots.

This is a *diagnostic route*, not permission to change the Grafana filters, deploy Functions, promote a generation, or mutate the router catalog. The repository map produced in CI is derived and non-authoritative; these versioned docs are the operational entrypoint.

## Verify the captured resource (no live mutation)

The connected Grafana CLI 1.7.1 in MarcoPolo is installed and documented in [marcopolo-cookbook/grafana](https://github.com/TeaShaman-cyber/marcopolo-cookbook/tree/main/grafana). Use an authorized private OAuth profile; never commit or print it. With that approved local profile:

```sh
D=/workspace/.config/gcx-tealaphid71
GCX_KEYCHAIN=off /workspace/tools/gcx/bin/gcx --context tealaphid71 \
  resources validate dashboards/session-search-candidate -p ./grafana --config "$D/config.yaml"
GCX_KEYCHAIN=off /workspace/tools/gcx/bin/gcx --context tealaphid71 \
  resources push dashboards/session-search-candidate --dry-run -p ./grafana --config "$D/config.yaml"
python3 -m unittest discover -s tests -p test_grafana_dashboard_contract.py
```

These are verification operations, **not** permission to run a real `resources push`. A live change requires an explicitly reviewed diff, normal repository change control, and post-deployment dashboard readback. Before any future refresh, inspect the live dashboard and compare its `spec` to this file; Grafana UI edits must not silently overwrite Git (or vice versa).

Acceptance snapshot 2026-11-01: server validation passed, dry-run passed, all nine panels and both datasource families preserved, resource spec equality verified against the direct live export. No dashboard mutation or alert creation was performed.


## Neon management telemetry (native pull, #386)

Grafana Cloud Infinity datasource `theseus-neon-monitoring` uses its
protected bearer-token field and allowed host `https://console.neon.tech`.
The credential belongs to the dedicated Session Search organization; it is
not a read-only credential. All configured monitoring queries are fixed
HTTPS GETs; this is a query convention, not a credential-level permission.
Do not export secure fields, copy credentials into Git or use this
datasource for unrelated queries. The existing candidate dashboard is unchanged.

`neon-management-recording-rules.json` captures the desired isolated group
`theseus-neon-monitoring` (18 rules, interval 180 seconds). Bind the current
Theseus Grafana folder UID and Grafana organization ID at deployment, not in
the manifest. Read back the live group before any PUT; only update this
dedicated group. The approved operator CLI/API uses its existing OAuth
profile, but the collection path runs solely in Grafana Cloud:

    Neon Management API -> Infinity backend JQ -> recording rules -> Mimir

No SQL connections, new compute wakeups, extra VM service, or notifications
are requested by these rules. The independent daytime SQL heartbeat remains.

Metrics have only the fixed shard_id and source labels:

- `theseus_neon_compute_active`: 1 active, 0 idle; unrecognized states map
  to null, not zero. Scrape failures are missing observations.
- `theseus_neon_compute_usage_seconds`: monthly project CU-seconds
  (divide by 3600 for CU-hours). A usage snapshot is not an event counter
  guaranteed monotonic across billing periods.
- `theseus_neon_active_time_seconds`: monthly project active seconds.

Project usage fields can lag the actual endpoint state. Sampling at three
minutes does not identify every transition or exact cold-start duration;
correlate with Neon operations and Tempo. These are control-plane samples,
not SQL execution latency or instantaneous CPU/RAM. At 18 rules and a
three-minute interval the nominal request volume is 8,640 GETs/day and
18 distinct series; verify actual evaluations and retention independently.

Deployment: load the manifest, bind folderUid on the group and folderUID
and orgID on each rule, then PUT only its dedicated group through
`gcx api /api/v1/provisioning/folder/<folderUid>/rule-groups/theseus-neon-monitoring -X PUT -d @-`.
Verify GET of the same group, per-rule evaluation health, and the exact six
shard labels for each metric in Mimir. Do not copy any bearer credential.
Rollback by pausing only these rules or removing only this dedicated group
after checking the UID set. Do not revoke unrelated keys.

## Arcade native pull and unified observation (#386)

`theseus-arcade-monitoring` is a dedicated Infinity datasource, with only
`https://api.arcade.dev` in the allowed host list and bearer authentication
stored in Grafana secureJsonData. Existing exe.dev `arcade-proxy-python`
remains the authorized operator/readback route; its provider-held key is not
accessible for transfer. Do not copy or print it. Native pull requires a
separate Grafana credential or explicit user entry of an appropriate key.
Arcade's platform-manager key can configure the project but cannot execute
tools; it is not read-only. Check live access after credential enrollment.

`arcade-recording-rules.json` is the proposed dedicated group, 5 rules at
180 seconds, scoped to the Session Search toolkit. Bind Grafana folder and
organization on deployment as for Neon; replace the two explicit Arcade
org/project ID placeholders with currently verified identifiers at deployment.
Do not enable until an authenticated
Grafana query succeeds and the backend time macros match a fixed source API
window. No input/output payload flags or identity labels. Three counts are
15-minute rolling snapshots, not counters: do not sum overlapping windows.
Two duration aggregates use completed runs with second-resolution timestamps;
they reject incomplete pages (>100 records), invalid timestamps and negative
duration, and emit no observation when empty. These describe whole recorded
execution, not per-attempt durations or end-to-end App timing. List records
may contain user IDs transiently at the Grafana backend; only aggregate
numbers and fixed toolkit/source labels are persisted to Mimir. No logs or
payload exports. The nominal five GETs per 3m are 2400 GETs/day; no tools
are executed by this collection.

`session-search-observability.json` is a separate dashboard, not a change
to the original candidate dashboard. It presents Neon Mimir, Arcade Mimir
and Tempo on one timeline. The Tempo scope is the actually observed
`issue137-candidate` environment at the Dec 2 checkpoint; do not silently
mix candidates or assume future deployment labels. The Arcade counts cover
the toolkit rather than the exact same individual requests as the traces.
No exact cross-system request-ID join, no population SLA. Empty panels are
not zero or proof of service health. Apply the reviewed dashboard to the
Theseus folder, with overwrite limited to its exact UID; read back the
panels and queries. Rule group is separate and must be independently
verified after first evaluation. No new VM service.


### Tempo metrics query contract

TraceQL `quantile_over_time(field, quantile)` accepts exactly one quantile per
query. The unified router MCP latency panel uses two separate targets for p50
and p95; each was executed against the observed candidate trace window. Tempo
metrics emit 3-second buckets in this environment, and zero buckets can mean
no matching spans rather than a measured zero-duration request. Interpret the
chart with the span count and sparse sample caveat; it is not a population SLA.


### Retrieval completeness vs transport success

The unified dashboard includes a router terminal-outcome panel grouped by
`session_search.result_status` (FOUND, NO_SIGNAL, PARTIAL) on observed MCP
parent spans. Arcade completed and HTTP 2xx are not evidence of full shard
coverage. Compare PARTIAL with shard timeouts in the same time range. This
is an observed trace count, not a search-only denominator or an SLA: requests
without recorded result status or missing spans are not counted.
