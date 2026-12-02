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
