# Cloud credential lifecycle

This project separates credential lifetime from disposable compute lifetime.

## Invariant

A successful synthetic smoke test does **not** authorize deletion of a cloud
resource that is the only verified holder of a manually enrolled credential.
Credential-bearing resources are retained until an independently verified
replacement already holds an equivalent credential and the replacement path
has passed its required readback. Compute executions may stop or scale to zero
without deleting the credential-bearing control resource.

The rule applies independently to:
- Grafana Cloud authentication used by operators;
- dedicated Grafana ingest tokens used by workloads;
- Azure secret objects / secret references that hold workload credentials;
- transient Container Apps Job executions and other disposable compute.

Deleting a Job, environment or resource group must never be treated as
credential cleanup unless credential retirement is the explicit goal.

## Manual-secret workflow

For secrets that trigger host safety checks when moved through keyrings or
agent scripts:

1. Build and verify all non-secret configuration first.
2. Expose one bounded interactive TTY prompt with hidden input.
3. The operator pastes the secret directly into the target enrollment flow.
4. Never print, read back, log, commit, place in command arguments, or return
   the secret to the assistant.
5. Verify only non-secret metadata (secret name/reference, target resource,
   provisioning state) and then verify the intended external postcondition.
6. Retain the credential-bearing target after acceptance. Future housekeeping
   requires either explicit credential retirement or verified replacement
   continuity.

A tmux prompt is an input mechanism, not durable storage. The durable copy
must live in the target cloud secret facility.

## Qdrant Cloud to Azure Container Apps: enrollment incident (2026-12-05, #500)

The supported operator route remains the existing keyring-backed
`az-owner` launcher on exe.dev. A working Azure login does not imply
that every secret-update operation is available through the agent host.

Observed behavior:

- Initial ARM deployment with a secureString parameter succeeded.
  Subsequent image-only Azure updates and metadata reads also succeeded.
- A combined semantic configuration / secret enrollment using
  `az containerapp update --yaml` was refused by the agent host before
  reaching Azure. Azure activity-log and resource readback showed no
  corresponding update. The refusal reason is UNKNOWN, not an Azure
  authentication failure or proven false positive.
- Installed Azure CLI 2.92.0 implements both YAML update and
  `containerapp secret set` by retrieving existing secret values and
  resubmitting them with changes. This is unnecessarily broad for adding
  one credential. It is not established as the cause of the host refusal.
  An ordinary pipe does not change that implementation. A direct ARM
  update preserving existing credentials without retrieving them has
  not been qualified; do not assume array merging preserves secrets.
- The initial Qdrant reader was incorrectly retained as a regular
  mode-0600 file on exe.dev. The owner directed deletion; absence of the
  file was verified. Mode 0600 is not a substitute for the existing
  GNOME Secret Service keyring. Do not retain workload secrets as
  regular disk files. Use the existing governed secret store when
  local retention is required, or direct target enrollment without a
  local copy. Do not expose secrets in logs, shell arguments or chat.
- Selecting a wrapped token in the browser terminal caused copying
  problems. Local SSH was not authorized; PowerShell was not an
  acceptable operator route. Neither is required for direct portal
  enrollment.

Actual owner-operated enrollment (no console copy):

1. In Qdrant Cloud, select the existing cluster, open API Keys and
   create a dedicated read-only key for Azure. Copy it using the
   provider's one-time copy control.
2. In Azure Portal, select the existing Container App
   `ss-user2-http-500` in `rg-ss-user2-runtime-412`.
   Expand **Security > Secrets** (Russian UI:
   **Безопасность > Секреты**), choose Add, name the secret
   `maxsim-read-key`, paste the new value and save. Leave the existing
   embedding and OTLP secrets unchanged.
3. Verify Qdrant key metadata and Azure secret names, revision and
   provisioning status without reading secret values. On 2026-12-05,
   Qdrant listed the replacement `ss500-azure-maxsim-reader-v2`;
   Azure listed `maxsim-read-key`, `embedding-credential` and
   `otlp-headers`; revision 0000003 remained ready and provisioning
   succeeded. This establishes enrollment metadata, not authenticated
   data-plane acceptance.
4. Bind the secret reference only when qualifying the actual semantic
   worker configuration. Verify a bounded authenticated semantic query
   and existing embedding/OTLP behavior before retiring the old
   Qdrant key. At the enrollment checkpoint the old key remains active,
   and the semantic route is not yet enabled.

This incident documents a necessary owner-side portal operation, not a
new default GUI-first policy or a method to evade host refusals.
Preserve the console-first route for independently permitted
configuration and verification. Keep credential enrollment separate
from changing generation artifacts, and never require repeated manual
key entry for routine corpus refresh.

Evidence: [#500](https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/500),
[CLI failure review](https://github.com/TeaShaman-cyber/theseus-session-search-lab/issues/500#issuecomment-7437579361).

## Azure USER2 / Grafana OTLP

Issue #412 established a working synthetic Azure -> Grafana path. The workload
uses a dedicated Grafana ingest token and a numeric Grafana Cloud stack/OTLP
identity. Container Apps Job executions are manual, bounded and disposable;
the Azure secret-bearing runtime is not disposable merely because a canary
execution completed.

If Azure asynchronous deletion has already begun, do not bypass regional quota
or create a second architecture merely to race cleanup. Reconcile deletion,
restore the retained runtime, manually enroll the existing dedicated token,
verify metadata without reading the value, and only then continue workload
qualification.

## Acceptance and housekeeping

Before retiring any credential-bearing resource, require all of:

- replacement target exists and is current;
- credential was manually enrolled or otherwise authorized at that target;
- target metadata/readback confirms the expected secret reference without
  revealing secret material;
- a bounded live call proves the replacement path;
- observability confirms the expected postcondition;
- the operator has not requested continued retention.

Absent those conditions, housekeeping stops at non-secret build caches,
completed executions and other reproducible disposable state.

## Current retained runtime for issue #412

The credential-bearing Azure runtime retained after experiment #038 is:

- resource group: `rg-ss-user2-runtime-412`
- Container Apps environment: `ss-user2-otel-412-runtime-env`
- manual job: `ss-user2-otel-412-job`
- Azure secret name: `grafana-otlp-token`
- Grafana Cloud stack / OTLP identity: `1891821`
- OTLP endpoint: `https://otlp-gateway-prod-eu-west-2.grafana.net/otlp`

The token value is intentionally not stored in Git and must not be read back by
automation. The job remains manual with retry 0. This resource group is retained
credential-bearing state, not disposable experiment cleanup. Do not delete or
redeploy it from a template containing a sentinel secret unless a verified
replacement already preserves credential continuity.
