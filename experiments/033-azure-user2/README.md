# Azure USER2 CPU synthetic parity pilot (#412)

Owner requested the existing Azure route rather than a different model. This
experiment executes the unchanged pinned `session_search/local_user2.py` from
main `4b3281fd548c8ca42ecffe084c1b08acaab6c164` inside a public digest-pinned
Python 3.12 linux/amd64 container. It uses only seven synthetic vectors
(four documents including a deliberately truncated long RU document, three
RU/EN queries), with exact local FP32 references. No corpus, credentials,
vector database, serving endpoint or Neon mutation. No image registry needed.

Preregistered in #412. Existing certificate-based az-owner wrapper matched
canonical Git. The original template `destination: none` was rejected at
Azure ARM preflight; `destination: null` passed. Actual environment had
null destination and null Log Analytics configuration, only Consumption.
Actual job config (image, command, full arguments, resources, manual
trigger, retry0, timeout900, parallelism1) matched the submitted template.
A single execution completed Succeeded, 73 seconds from start to end.
The script raises on any norm/dimension/nonfinite violation, cosine below
0.99999, max absolute error above 0.0001, or any of three ranking differences;
bootstrap subprocess propagates failure. Therefore exact config readback
and terminal execution success establish the threshold check for this
fixture. Numeric console log retrieval failed (ephemeral logs), so no
measured exact cosine/error or model-only throughput is claimed.

Nominal allocated execution resources are 146 vCPU-seconds and 292 GiB-seconds
using Azure's elapsed time, not measured billing. Free grant is shared,
not a hard spending cap. No cost-free assertion until billing settles.
The sole Microsoft.App provider was registered for this test; registration
retained for continuing work, no RBAC changes. Temporary pilot group is
removed only after exact owner/roster and terminal execution verification.
See issue for independent cleanup receipt. No persistent service deployed.

## Replay (local, no Azure mutation)

From repository root, with the verified existing USER2 environment:

```
PYTHONPATH=. python experiments/033-azure-user2/parity.py --model "$MODEL" > reference-new.json
python experiments/033-azure-user2/job_template.py --reference experiments/033-azure-user2/reference.json > template.json
```

The archived reference is public synthetic data; never substitute private
corpus/query inputs into this pilot. The template must be regenerated with
the exact adapter source. Compare SHA256 with result.json. The observed pip
versions are pinned but this is not a full wheel hash lock; bootstrap installs
from public repositories at runtime. Model artifact digests verified by the
existing adapter. No automatic registration, provisioning or trigger in the
generator. Azure ARM deployment/start remain explicit operator steps, with
separate cleanup and budget review. No production qualification or approval
to transmit private text. Next establish reusable content-keyed cache across
source generations, and qualify a request/batch backend before corpus use.

Microsoft Learn: https://learn.microsoft.com/azure/container-apps/billing ;
https://learn.microsoft.com/azure/container-apps/jobs ;
https://learn.microsoft.com/azure/container-apps/log-options .
