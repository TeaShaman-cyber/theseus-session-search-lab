# Timed abstract model of federated Session Search (#386 / #359)

Research-only. No production deadline, schema, auth, heartbeat or deployment
change. Reuses the existing Node test and router outcome matrix approach.

## Abstraction and traceability

Reference: accepted main 89df786cf72d1c0ce85372bf5419761928cd7e80,
`functions/router/handler.mjs`, `core.mjs`, `session-browse.mjs`;
MCP strict/recall/auto contract, and #386 cold/warm trace observations.
The model is independent of the router source; it imports no production
implementation. The differential test imports the actual handler and merge.

Selected catalog is static, nonempty, with unique shard identities and pinned
generations. Each shard independently starts in READY or NOT_READY. READY
dispatch is abstracted to one of:

* EMPTY (valid complete miss), HIT (valid nonempty response),
* STALE (wrong generation), ERROR (transport/body failure),
* TIMEOUT (no accepted response before deadline).

NOT_READY dispatches no request. For each of the four finite reply kinds,
the time relation to the deadline is partitioned into BEFORE, EQUAL with
reply first, EQUAL with timer first, AFTER. A never-returning request is
separate. That gives 18 local input classes, six terminal classes.
We model completed body parsing, not just HTTP headers. All other validation
classes remain covered by the preexisting outcome matrix; duplicate groups,
ranking, dynamic catalog changes, simultaneous client requests, retries at
the gateway and provider internals are outside this model.

In the ideal logical clock, accepted response at t wins when t < D or when
t = D and its event executes first. Otherwise TIMEOUT at D; a late completion
cannot change the published result. The wave time is the maximum of terminal
times, not their sum. The terminal result is PARTIAL if any selected shard is
unavailable, FOUND if complete with hits, otherwise NO_SIGNAL. Healthy results
retain exact shard/generation provenance even on PARTIAL. AUTO may run recall
only after a complete strict NO_SIGNAL, and only once. Browse uses the same
time partition; failure must not advance the cursor.

## Exhaustive finite checks

Run `node --test functions/tests/router-timed-model.test.mjs` under Node 22
after the repo's normal dependency installation.

* All 6^6 = 46,656 **labelled terminal combinations** of six shards, not just
  one-failure-at-a-time or random permutations: actual grouped merge equals
  reference for status, exact unavailable set, queried set and healthy
  representative provenance. Distinct synthetic texts, limit >= 6.
* 18^2 x 3 + 17^2 = 1,261 actual two-shard handler traces, all initial pairs
  in strict, recall and auto; all reachable second-wave local input pairs
  after a representative complete strict miss (static readiness excludes
  NOT_READY in wave two). No claim of exhaustive six-shard timed
  interleavings. A deterministic virtual event scheduler drains promise
  jobs after each event; both tie orders, delayed and never-resolving body,
  exact generation, dispatch mode/count and logical finish time checked.
* 18 actual browse traces, including both tie orders and delayed cursor.
* Integer feasibility interval checked against brute-force small domains.
* 4,428 reachable two-shard candidate-policy cases across horizons 10/15/20
  (cap 10); no horizon overflow or false complete miss on exhausted budget.
  This is a model of a **candidate**, not a conformance claim for deployed
  code. The nominal logical timer assumes event-loop progress. A separate
  handler witness delays timer delivery by two logical units: deadline 10,
  body at 11, timer at 12, actual valid reply completes at 11. Thus the
  nominal timer alone is not a hard elapsed-time bound.

These are finite-domain model/conformance checks plus an algebraic timing
argument, not a proof of arbitrary real execution, network latency or
provider availability.

## Parametric result, not timeout tuning

Let B be the outer budget, H a **proven bound** on aggregate non-modelled
overhead (including event-loop delay, setup, serialization, telemetry flush,
outer transport; do not double count dispatch delivery), U a **proven bound**
on complete valid shard delivery within each wave, D the fixed per-wave
deadline. With ideal clocks and strict margin at ties, a sufficient guarantee
for two waves is:

    U < D
    2D + H < B

For integer milliseconds the feasible set is exactly
[U + 1, floor((B - H - 1)/2)], intersected with positive integers, or empty.
This follows directly by solving the two inequalities. The guarantee is
worst-case under the stated independent bounds; it is not necessary for
every individual successful request. Browse and strict-only use one wave,
so their analogous upper constraint is D + H < B.

For the observed Arcade worker configuration B=30000 (configured, not a
verified end-to-end hard bound):

| D (ms) | Necessary reserve constraint for this guarantee |
| ---: | --- |
| 5000 | H < 20000, U < 5000 |
| 10000 | H < 10000, U < 10000 |
| 12000 | H < 6000, U < 12000 |
| 14000 | H < 2000, U < 14000 |

No proof of U or H from production yet. The four historical cold incidents
give only estimates to DB-client completion, up to 9348.6ms, not complete
delivery upper bounds. The measured ordinary cold/warm trace is a sample.
The delayed timer counterexample excludes any unconditional hard bound
from setTimeout alone. No finite deadline can guarantee accepting all
arbitrarily slow finite responses while also guaranteeing bounded completion.

## Candidate policy: shared logical horizon

Instead of independently spending D twice, reserve H and a strict boundary
margin from B; let horizon = B-H-1. First wave deadline is min(cap, horizon);
a second wave is admitted only after complete strict miss and receives
min(cap, horizon-firstElapsed). A skipped recall on exhausted horizon must
remain explicitly incomplete, not complete NO_SIGNAL. The abstract reason
RECALL_BUDGET_EXHAUSTED is not a proposed API code acceptance yet. No retry
of PARTIAL and no extension of generation authority.

For the **hypothetical** B=30000, H=3000, cap=15000:
* strict empty at 500, recall hit at 14500: fixed 12000 returns PARTIAL,
  shared horizon returns FOUND after 15000 logical ms.
* strict empty at 14000, recall hit at 14000: fixed 15000 returns FOUND
  at 28000, potentially exceeds 30000 with H. Shared horizon returns
  explicit PARTIAL by 26999.
* If strict finishes exactly at the horizon, recall must not claim a complete
  miss. Counterexample included in the test.

Proof within model: each wave finishes no later than its assigned deadline;
the second is bounded by the residual horizon. Summing yields elapsed <=
horizon. This is conditional on a bound on external overhead and timely
timer delivery (or a validated absolute deadline mechanism). The policy
cannot resolve an unbounded environment or promise every shard answer.

Decision: keep production unchanged. Establish B/H/timer-progress evidence
and test the chosen shared-budget policy against actual implementation
and isolated runtime before considering promotion. Compare strict, auto,
browse and late/stale/cold/hung outcomes separately; preserve PARTIAL.

## Verification receipt

On the isolated research branch, all seven new tests pass, and five targeted
single source mutants were each rejected by assertion failure: auto escalates
PARTIAL, grouped merge ignores generation mismatch, search omits timeout
race, search omits abort signal, browse omits timeout race. Mutants were
restored and the production source diff was empty before canonical QA.
Abort signal verification is not proof of cancellation of upstream SQL.
Canonical dev check: 892 Python / 183 Node tests, DEV_CHECK_PASS.

## Refinement: path-sensitive fixed-deadline bound

The conservative 2D + H condition above treats both waves as spending D.
If independently justified bounds Us and Ur exist for all valid complete
strict and recall deliveries, respectively, a tighter conditional result
follows from the control flow, not a latency distribution.

Assume D > max(Us, Ur). The first wave alone finishes by D (including a
hung shard). A second wave is reachable only after strict NO_SIGNAL, hence
all first-wave replies were valid complete misses and its elapsed time
was at most Us. Recall can still hang and spend D. Therefore the exact
worst-case model bound, when those extremes are admissible, is Us + D + H,
not 2D + H. Integer feasible range:

    [max(Us, Ur) + 1, B - H - Us - 1]

The independent small-domain trace enumeration verifies the interval
against all successful strict/recall completion times and either wave's
hang. This strengthens the sufficient guarantee without permitting false
NO_SIGNAL, but depends on a bound on complete strict delivery, not merely
its typical runtime.

Hypothetical B=30000, H=3000, Us=Ur=10000 gives D in [10001,16999],
compared with conservative [10001,13499]. If Us=1000 and Ur=14000, the
path-sensitive range is [14001,25999]. Neither set of U/H assumptions
has been established for the actual Neon/Arcade environment. Do not select
production D from these examples. Without a verified Us, retain the
conservative two-wave budget or shared-horizon policy with explicit
incompleteness. The model now has eight tests; this refinement does not
modify production.

## Critical-path interval extension (2026-12-02)

For a complete wave let a_i be the offset from its first dispatch start,
b_i the matched DB-client span duration, d_i the router dispatch duration,
and r_i=d_i-b_i the residual. With valid nested duration observations:

    W = max_i(a_i + b_i + r_i)
    router_elapsed = sum(reachable wave W) + H_router

H_router includes the inter-wave gap and handler work outside wave hulls.
Start offsets are rounded to whole ms; durations to 0.001ms. The residual
is not pure network delay; DB-client includes more than SQL execution.
A separately timed host invocation has an outer residual (wall minus handler),
not necessarily within the configured Arcade worker budget.

For nonnegative component intervals, the enclosing wave bounds are

    lower = max_i(sum_j lower_ij)
    upper = max_i(sum_j upper_ij)

Monotonicity proves soundness even with correlations. Bounds are attained
for a rectangular feasible set by the all-lower/all-upper assignments.
Additional correlations may narrow the feasible envelope. An unbounded
upper interval remains unbounded; this is a latent completion envelope,
not a promise to wait indefinitely under the actual deadline. The observed
dispatch timeout cannot be interpreted as a completed latency.

The executable model is independent of the runtime implementation.
`functions/tests/router-critical-path-model.test.mjs` enumerates 6^6 =
46,656 interval boxes for two shards with three integer components each,
and 1,000,000 feasible points across those boxes; it also checks invalid
inputs, censoring, bottleneck switching and observed-wave replay.

`critical-path-observed.json`: sanitized numeric observations from six
complete router parent requests, seven complete waves, 42 matched
dispatch/DB-client pairs. Explicit dispatch-span-ID joins; parent request
grouping, then successive six-shard waves. Every dispatch had error_class
none; no query, response, private request reference or credential in fixture.
The source window and trace provenance are recorded in #386. Observed
handler residuals after summing wave hulls are ~0.8–13.1ms (rounding applies).
Four bounded negative App controls have host residuals ~4.53–8.03s.

Replay holds all other observed components fixed and removes either b or r.
These are idealized sensitivity ceilings for that component, not achievable
speedups or causal estimates (real optimizations can change other costs).
The critical path may switch shards after a change. In particular, summing
the largest DB-client and largest residual across different shards
overestimates the actual parallel wave.

| Wave (fixture request/wave) | Observed W ms | DB removal gain ms | Residual removal gain ms |
| --- | ---: | ---: | ---: |
| 1/1 | 902.8 | 119.3 | 710.3 |
| 2/1 | 519.7 | 38.9 | 418.3 |
| 2/2 | 1289.6 | 775.6 | 321.2 |
| 3/1 | 996.2 | 52.7 | 826.8 |
| 4/1 | 386.2 | 30.4 | 353.8 |
| 5/1 | 488.8 | 35.0 | 452.8 |
| 6/1 | 388.8 | 23.9 | 354.9 |

The two-wave positive example shows a real DB-intensive second wave; a
blanket claim that SQL is always cheap is falsified. For these complete
warm-path negative controls, the outer residual dominates host wall time.
These seven waves do not identify the censored tail or a population
distribution. No new deadline is justified by this small sample.

Repo Search recovered the min-plus formal statement
`PaperStatements.lemma_36a_min_plus_below` in corpus anthropic-3sum-apsp,
revision e1a4e6508154ea59f030480661590a9fe3018011, with source and
ThreeSumApsp dependency context FOUND. It concerns a min-plus matrix product
lower bound; it is a useful analogous algebra, not a proof of this model.
The interval formula above follows directly from monotonicity of max and
addition. No new theorem dependency or Lean certification claimed.

### Outer timing follow-up

Existing Arcade SDK operator route (Cloud Shell #4) successfully reads the
Tool Executions count, list and per-execution attempt metadata. The earlier
raw HTTP 403 was route-specific; exact transport cause is unknown. Four
records in the bounded control interval, ordered chronologically, each had
one successful attempt; timestamp differences were 2, 1, 1 and 1 seconds
(second-resolution timestamps). The corresponding host wall measurements
were 5670, 8421, 5022 and 5958ms. This is chronological matching, not an
exact cross-system request-ID join. The observations support a substantial
residual outside the recorded attempt, but cannot distinguish host,
pre-execution gateway and post-execution transport delays. No retry
occurred in these four records. See #386 for provenance. No credentials,
payloads or personal identifiers are included.

The model rejects waves lacking any zero start offset: offsets are defined
relative to the earliest observed dispatch, not the parent request start.
An intentionally shifted copy of the witness now fails validation.

## Late server completion and partial identification (2026-12-02)

The five timeout dispatches in the bounded Nov 30–Dec 2 observation window
are preserved in `late-shard-observed.json`. Four have an explicit
router-dispatch-ID join to the DB-client span and its shard search parent.
Each matched parent reports 2xx and error_class=none; one FOUND and three
NO_SIGNAL. The fifth has no joined parent evidence, not a proven failed SQL.
Source trace provenance and cross-clock estimates are in #386.

The two xAI handler durations (7739.383 and 8889.228 ms) exceed the nominal
5s router deadline even without subtracting timestamps from different
clocks. This shows useful server-side work can outlast the router wait.
A shard's completed FOUND is not a delivered result, nor proof that a
particular group would enter the merged global top-k. No accepted HTTP
delivery after a timeout is observed.

For a **conditional, unchanged-work replay with ideal timer progress**, let
L_i be the possible time of valid complete delivery after dispatch. The
nominal timeout and observed handler duration give the model interval

    L_i in [max(D_old, handler_duration_i), +infinity]

where missing handler evidence contributes no extra lower bound. This is
not an unconditional causal bound on a different deployment: abort,
warming, scheduling, and changed timeout policy may alter the path. Do
not use cross-service timestamp differences as exact elapsed times. A
server parent ending is not an upper bound on delivery.

For any rectangular set of delivery intervals [l_i,u_i], the number C of
deliveries strictly before D is bounded by

    sum_i 1(u_i < D) <= C <= sum_i 1(l_i < D).

Each indicator is monotone in latency; all-upper and all-lower assignments
attain the extrema on the rectangular model. Correlations can only narrow
the envelope. Strict admission deliberately excludes deadline ties; it
does not assert that the existing runtime always rejects ties.

| Candidate D | Guaranteed recoverable | Possibly recoverable |
| --- | ---: | ---: |
| 5s | 0 | 0 |
| 6s | 0 | 3 |
| 8s | 0 | 4 |
| 9s | 0 | 5 |
| 10s | 0 | 5 |
| 12s | 0 | 5 |

These are sharp conditional bounds for the five observed censored
dispatches, **not estimates of future recovery rate**, nor proof that
raising a deadline causes additional results. The unknown fifth and
all unobserved transport tails remain unbounded. The new tests enumerate
864 interval/deadline cases and 4000 feasible assignments, plus the
frozen witnesses and invalid inputs. Existing timer-race conformance
tests remain unchanged.

### Preregistered next live measurement (not yet executed)

Prefer an existing authenticated operator route that preserves credentials.
If unavailable, use the already documented issue-tracked disposable
sanitized diagnostic pattern (runbook and #331), on a dedicated isolated
target, never the canonical worker or a retained rollback asset.
The current router project has 10 branches and the organization is on Free;
the published Free limit is 10 branches/project
(https://neon.com/blog/neon-free-plan-1-gb-per-project). Do not create an
11th branch, delete a historical candidate, change billing, or copy runtime
secrets to work around this. Current native CLI supports list/get/deploy
but no authenticated invoke command. Resolve the isolated target and
its lifetime/rollback ownership before deployment.

Protocol:
- Compare the current 5s decision against a separate bounded 15s observation
  horizon on the same invocation; don't issue duplicate shard requests
  just to compare deadlines. 15s is an experimental cap, not a proposed
  production policy. Never expose a diagnostic route publicly without
  existing authorization controls; do not broaden existing permissions.
- Observe monotonic dispatch-to-valid-body completion time, completion
  class, nominal 5s decision, actual terminal time, and exact generation
  validation. Emit only approved aggregate timing/status metadata, not
  text, credentials, or payloads. No feedback writes.
- Stratify by passive observed active/idle state and strict/recall mode;
  record unknown state as unknown. Do not force production compute
  suspension or change the heartbeat. Start with one bounded read-only
  control per mode and expand only within verified resource limits.
- Preserve right censoring at 15s; late success must pass full generation
  and response validation. Failed/invalid replies are not valid deliveries.
  Record monotonic timings at the observer, with native phase logs and
  trace correlation for mechanism attribution.
- Separate direct diagnostic timings from Arcade attempt time and ChatGPT
  host time; this target does not prove an outer-budget bound. Accept a
  pilot only after observing an authenticated end-to-end control, no
  production identity/config changes, and independent cleanup/readback of
  temporary resources. If no late complete delivery is observed, report
  the experiment inconclusive for that tail.

No live extended-horizon request, resource provisioning or deadline
change is claimed by this extension.

### Live synthetic observer calibration (2026-12-02)

The owner authorized a separate Free Neon project for #386. Native CLI
creation and independent readback succeeded without changing existing
branches or billing. The laboratory uses PostgreSQL 17, fixed 0.25 CU,
and the router's aws-us-east-2 region.

The standalone Function in `functions/experiments/late-delivery` performs
one fixed synthetic pg_sleep query per authenticated POST. No production
catalog, database, bearer, corpus, or feedback configuration is present.
An independently generated random lab token is held in a private local
file; only its SHA-256 digest is configured in the disposable Function.
An unauthenticated POST returns 401. The three allowed paths perform fixed
0.1, 7.7 and 8.9 second delays; arbitrary durations and other paths are
rejected before SQL. Errors are sanitized.

The operator observer measures dispatch through validated response-body
completion with one monotonic clock. A 5s shadow timer observes the old
decision without cancelling the request; an independent 15s abort signal
bounds the observation. No duplicate call is sent at the shadow deadline.
Like any JS timer, that abort is subject to event-loop scheduling, and the
observer separately classifies actual elapsed time against 15000ms.

First live run is frozen in `live-synthetic-observed.json`. Both late
responses were delivered and validated at 7.914s and 9.328s, after the
5s shadow timer. The frozen corrected replay records 7.834s and 9.341s. These are actual end-to-end HTTP observations
of controlled synthetic SQL work, not measurements of the production
shard tail or the Arcade/ChatGPT budget. They do not prove that a production
request would behave identically if its deadline were extended.

Reproduction: deploy the directory from a checked-out revision to the
issue-owned isolated project using native Neon CLI and nodejs24. Supply
only the SHA-256 of a fresh 32-byte random token encoded as 64 lowercase
hex characters (Python secrets.token_hex(32)) via PROBE_TOKEN_SHA256; rely
on Neon DATABASE_URL injection for this isolated database. Supply the
exact independently verified lab invocation URL via SS386_LAB_URL and
the lab token via SS386_LAB_TOKEN in the private operator process
environment; neither belongs in Git or command output. Bind each deployment
with a fresh 64-character hexadecimal nonce via PROBE_REVISION and provide
the same expected value via SS386_LAB_REVISION. Reject stale bindings.
Record the source-tree digest, deployment readback and nonce in the
non-secret observation receipt. Run
`node functions/experiments/late-delivery/observe.mjs`.
No arbitrary local file reads, redirects, or retries. Keep only numeric
and status observations; delete the disposable Function and local
token/config after the trial. Preserve the authorized lab project for
subsequent research; leave its compute eligible for auto-suspend.

Review correction: the shadow timer callback order and a strict elapsed
5s threshold are separate fields. A valid late response before a delayed
callback is COMPLETE under the shadow race but TIMEOUT under strict elapsed
time. A matching observation-horizon abort is CENSORED, with elapsed time
but no invented delivery time. Other failures remain distinct. The first
frozen receipt predates these extra fields; its two late cases explicitly
recorded the shadow callback firing, so their classifications agree.
Six deterministic observer tests cover these boundary cases. The corrected observer also
completed a fresh live run (see live-synthetic-replay.json); all three
responses were valid, and the two delayed cases were both shadow and
strict TIMEOUT but COMPLETE within the observation horizon. The subsequent bound
calibration (live-synthetic-bound.json) verifies the deployment nonce
and freezes the exact source file digests, deployment ID and timing
observations: 1.107s, 7.840s and 9.310s. The stale-binding regression
test rejects the same valid-looking payload from another deployment.

The next real-shard experiment requires a supported authenticated operator
binding to the existing protected serving endpoints. A new project does
not inherit another project's Function auth environment. Do not copy
production credentials to the lab to obtain a result. Until that binding
is independently established, production extended-horizon delivery
remains UNKNOWN. No production deadline change is authorized by this pilot.

The final observer review aligns shadow timer registration with the actual
router: start the request (including its synchronous setup), then register
the timer. The strict clock still starts before dispatch. A censored
observation lasting at least 5s proves that the strict deadline was missed,
while delivery time remains unknown. Malformed lab URLs and failures of
the unauthenticated control request are reported by sanitized error class.
The earlier live receipts describe their respective historical source
versions, not the current observer implementation. Regression tests
cover timer registration, censoring, and failure sanitization.

### Minimal reliability intervention

Following the owner decision in #386, the candidate router change retries
a timed-out search shard once, using the existing 5s attempt timeout.
The same input and pinned generation are sent with a fresh abort controller
and a separate existing dispatch span. Successful responses (including
NO_SIGNAL), non-timeout errors, unready shards, and binding failures do
not trigger a retry. The final attempt outcome enters the existing merge
once; a late response from the first attempt cannot replace it. Auto
recall remains conditional on a complete strict miss. Browse and feedback
are unchanged. Nominal waiting is at most 10s per wave (20s for two waves),
not a hard elapsed-time guarantee. Server work may continue after abort;
the retry therefore may duplicate read-only work. Existing Grafana dispatch
counts now count attempts rather than unique shard/wave combinations.
Compare those with terminal parent outcomes; a recovered timeout is not
a failed search. No adaptive policy, new service, or heartbeat change.
The timed model retains its original no-retry baseline for historical
bounds and separately checks the actual retry policy. This is a source
change, not evidence of deployment or measured production recovery.
