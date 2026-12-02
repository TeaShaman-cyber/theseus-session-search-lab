# Router Failure Isolation

## Purpose

Federated Session Search must continue returning useful healthy-shard results when one selected shard becomes unavailable or stalls. One failed shard must not block the aggregate indefinitely.

## Requirements

### Requirement: Bounded shard failure isolation

The router MUST independently bound each search attempt to a selected shard by the configured application attempt timeout (`shardTimeoutMs`, default 5000 ms). Only a first attempt classified as TIMEOUT MUST receive one retry, using the same pinned generation and input, a fresh abort controller and the same attempt timeout. The nominal search-shard waiting budget per search wave is therefore twice the configured attempt timeout, not a single attempt timeout. A completed first attempt, including NO_SIGNAL, or any non-timeout failure MUST NOT trigger a retry.

After the final permitted attempt, a failed shard MUST be classified as unavailable, while completed healthy-shard results remain eligible for the merged response. The final outcome alone MUST enter the merge for that shard. An abandoned first attempt's late response MUST NOT replace it. Auto mode MAY start its existing recall wave only after a complete strict miss; it does not retry the whole wave as a failure recovery strategy.

When at least one selected shard is unavailable, the router MUST return an explicit PARTIAL result rather than waiting indefinitely or discarding healthy results.

## Constraints

- A transport connection that remains open without completing MUST NOT bypass the per-attempt application timeout. Each timer bounds the wait including response-body parsing, subject to event-loop scheduling; this is not a hard wall-clock guarantee.
- Failure isolation MUST apply before the aggregate wait can block on every selected shard.
- Timeout handling MUST preserve the same provenance and deterministic merge semantics used for other unavailable-shard outcomes.
- The retry is restricted to search dispatches. Browse retains its existing single-attempt timeout; feedback writes are not retried by this policy.
- Aborting an attempt does not establish server-side cancellation. The retry can duplicate read-only work.

## Spec Dependencies

_none_
