# USER2 cloud serving candidate (#500)

Build the image from an exact reviewed commit's tracked `session_search/`,
`deploy/user2/` and `LICENSE` in an isolated
build context. Copy only the five independently verified public model files
into `model/`; `verify_model` checks their exact roster and digests before
build and again in the image. No corpus, receipts, `.git`, secret files or
operator environment is included. Example from that isolated context:

    docker build -f deploy/user2/Dockerfile -t session-search-user2:candidate .

Use the already verified `deepvk/USER2-small` revision
`23f65b34cf7632032061f5cc66c14714e6d4cee4`. Keep the model and project Apache-2.0
license/attribution in any distributed image; this local acceptance image is
not a released image. Review dependencies before publishing. The previously observed USER2 dependency versions and pinned base are
reused. The full resolved Python 3.12 linux/amd64 wheel roster is pinned
by SHA-256 in `requirements.lock`; install refuses source distributions
and dependency resolution, and pip check verifies consistency.
Gunicorn 27.0.1 is explicitly pinned. Worker runs as a real non-root OS user,
loads the verified model once, uses one synchronous worker, and disables
access logging. No runtime model/package download. `/health` is a minimal
readiness response only; authenticated `/v1/embeddings` remains unchanged.

## Azure candidate (not an automatic deployment)

`containerapp.template.json` declares one HTTP Container App in the existing
`rg-ss-user2-runtime-412` group/environment `ss-user2-otel-412-runtime-env`.
It does not declare or replace the existing Job, environment, registry,
Log Analytics, storage, role grants, or App. The existing group is a required
operator-selected target. Supply the actual released image's **registry
manifest** digest (not local Docker config ID), reviewed version, and dedicated
secure parameters using the existing operator-owned Azure secret enrollment
surface. Never enter real secrets in shell arguments, Git or logs. Existing
Job's manually enrolled Grafana secret is not copied or retrieved; enroll a
dedicated OTLP header for this app or use the approved existing secret mechanism.
This encoder has no Azure service credentials or Azure resource calls.
Managed Identity cannot authenticate the non-Azure Grafana OTLP service
or incoming HTTP callers. Do not assign new identity or roles solely to
satisfy a generic resource-type warning.
The candidate expects an anonymously pullable, reviewed image (no corpus or
secrets in image). A private image requires separately approved registry read
binding; do not make a private package public as an automatic workaround.

The candidate uses the existing North Europe Consumption profile, 2 CPU/4 GiB,
one replica maximum, zero minimum, HTTPS-only external ingress (bearer required
for inference), explicit health probes and existing Grafana endpoint. No App
router binding before candidate acceptance. Scale-to-zero is not a spending
cap; provider free-grant remaining, requests, cold-start and egress must be
qualified. The free grant is subscription-wide, billed-usage absence is not
proof of available grant. See Microsoft billing documentation. Do not execute
ARM deployment with synthetic validation parameters or overwrite enrolled
secrets on subsequent deploys. Preserve existing Job, source generations,
Qdrant Cloud and current lexical route. Roll back by disabling the semantic
router mode, then retiring only the HTTP candidate after explicit authorization.

Acceptance: actual image digest readback, cold startup/health, unauthenticated
401, authenticated query and complete document-window parity, exact Grafana
trace/metric readback, measured resource/time bounds; then generation-bound
Neon source retrieval and existing App integration. No private inputs during
synthetic runtime acceptance.
