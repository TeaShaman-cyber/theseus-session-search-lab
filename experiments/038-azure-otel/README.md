# Azure USER2 OTLP canary (#412, #109)

Synthetic-only follow-up to 033. Owner requests manual credential enrollment in
cloud UI; never retrieve or transport keyring secrets or reuse the Vercel token.
Use a dedicated ingest-only Grafana access policy token with metrics:write and
traces:write. The native SDK reads its standard OTLP environment variables.

The generator embeds only public synthetic fixtures and pinned source manifest
from accepted Session Search main 7a4fa6f15858eaa63036756fda88cf413eaca6bf.
It fetches those exact files from the public repo and verifies their SHA-256,
and reuses the 033 Python image digest, model revision, model digests and
observed Python package pins. OTel root dependencies follow main's pin; this
is not a fully locked wheel bundle. No corpus files or credentials.
Public installer subprocesses exclude OTEL_* and GRAFANA_OTLP_* from their environment.

The ARM template creates exactly one Consumption environment and one manual
job (2 vCPU/4 GiB, parallelism1, retry0, timeout900s, no ingress, no schedule,
no Log Analytics, no registry). No real secret value embedded. A nonsecret UNCONFIGURED sentinel and native
secretRef are provisioned before manual enrollment. No automatic execution.
It fails before bootstrap if the token or numeric instance ID is missing.
Initial endpoint follows the existing governed Repo Search gateway
(otlp-gateway-prod-eu-west-2.grafana.net); confirm against Grafana's OTLP tile.
Use the existing session-search-otel policy after checking its write scopes.
Manually create a distinct canary token. Azure Portal: replace the sentinel
in secret grafana-otlp-token (GRAFANA_OTLP_TOKEN already references it);
set GRAFANA_OTLP_INSTANCE_ID to the numeric OTLP instance ID shown by Grafana.
The application uses the standard Basic authorization header in process;
no manual base64, keyring lookup, token in arguments, or credential transfer
by agent scripts. Do not copy the Vercel token. Never redeploy the initial
template after manual enrollment because it would restore the sentinel.
Only invoke the fixed job definition once after independent non-secret
configuration readback. Never list or display secret values.

Local acceptance: actual pinned USER2, exact seven vectors and all three
rankings, two success and one validation-error span under predeclared IDs
plus one load span. In-memory SDK exporter only (no cloud delivery).
Initial local run failed due to stale research package shadowing PYTHONPATH;
fixed by running in current source worktree. ARM template static checks and
Azure deployment validate succeeded. The raw-token enrollment variant
passed the same real model/trace tests with synthetic auth only; no real
token was used. The first header-only job was deployed and verified with
zero executions; enrollment variant submitted before any secret entry. The real Azure invocation and independent
Tempo trace and Mimir metrics readback remain pending manual enrollment.
SDK flush is not proof of ingest. No production service or private data use.

Replay generator from this research branch:
  python -B experiments/038-azure-otel/template.py --trace-ids experiments/038-azure-otel/trace-ids.json
Initial header-based template SHA256: 55dc474b34b0383d1947dc4abce2e3f7307ef40707cefb43f1481a84405c160d
Manual raw-token enrollment template SHA256: 4154a3d64bc71a53c8e86076939f39bd6bbbe97faaee7847d855502382e26ec4
Do not repeat provisioning or execution blindly; reconcile resource and
execution inventory. Retire only the isolated pilot group after receipt and
confirmation; remove/revoke dedicated canary token through the operator UI
when no longer needed. No claim of actual zero billing; one execution nominal
ceiling 0.5 vCPU-h/1 GiB-h at the configured timeout.
