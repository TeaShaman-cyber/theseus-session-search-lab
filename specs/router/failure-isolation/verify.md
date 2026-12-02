# Verification: Router Failure Isolation

## Requirements

### Requirement: Bounded shard failure isolation

#### Scenario: One stalled shard cannot block healthy results indefinitely

- **GIVEN** a federated search selects at least two READY shards
- **AND** one shard returns a healthy result while another never resolves either attempt
- **WHEN** the stalled shard reaches the first configured attempt timeout
- **THEN** only that shard receives one retry with a fresh abort controller
- **AND** when the retry reaches its configured attempt timeout, the stalled shard is classified as unavailable
- **AND** the router completes after at most two nominal attempt timeouts per wave (subject to event-loop scheduling and processing overhead)
- **AND** the response is PARTIAL
- **AND** the healthy shard result and its provenance are preserved

#### Scenario: A timed-out shard recovers on the second attempt

- **GIVEN** a first attempt times out and a second attempt returns a valid pinned result
- **WHEN** the router merges the final outcomes
- **THEN** the successful retry participates in the merge exactly once
- **AND** a late first response cannot replace that result
- **AND** other successful shards are not queried again within the wave

#### Scenario: Non-timeout outcomes do not trigger recovery retries

- **GIVEN** a completed FOUND or NO_SIGNAL result, a non-timeout failure, or an unready shard
- **THEN** no timeout recovery retry is issued for that shard
- **AND** auto recall still requires a complete strict miss
- **AND** browse still uses a single attempt
