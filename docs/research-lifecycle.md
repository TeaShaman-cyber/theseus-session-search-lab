# Research lifecycle

```text
IDEA -> SPECIFIED -> RUNNING -> VERIFYING -> ACCEPTED | REJECTED | INCONCLUSIVE
```

An experiment begins as an Issue. Commits advancing an open research question reference that Issue with `refs #N`. Execution success is not scientific acceptance. Important results carry a receipt that names the exact source revision/artifact and the verification postcondition.

## Separate scientific acceptance from serving acceptance

`ACCEPTED` in the experiment lifecycle means the preregistered research claim is supported by its frozen evidence and verification. It does **not** mean the result is deployed, discoverable by ChatGPT, or suitable as a production default.

For agent-facing retrieval work, track a separate serving chain when needed:

```text
RESEARCH_ACCEPTED
  -> OPERATOR_QUALIFIED
  -> RUNTIME_DEPLOYED
  -> DISCOVERY_REFRESHED
  -> APP_RELEASED
  -> HOST_VERIFIED
```

Do not make production rollout a prerequisite for continuing independent research unless the next experiment specifically requires the production surface. Conversely, do not infer retrieval quality from successful deployment. See `docs/semantic-pilot-rollout-retrospective.md` for the #390/#500 case study.
