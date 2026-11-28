# Pilot 2: flatten nested identity handling, retain exclusive alternatives (#355)

Target: normalize_artifact in session_search/artifact.py, a measured CRAP hotspot.
Scope: separate identity selection from duplicate processing within the message
loop. Keep else when the alternatives are exclusive; no artificial continue,
early exit, helper extraction or repeated predicate. No production data used.

## Matched results

| Arm | Commit | CC | Covered/total | CRAP |
|---|---|---:|---:|---:|
| Prior experiment, original artifact code | 25c8230 (artifact code unchanged since main) | 87 | 46/56 | 130.0997 |
| Tests only | a26371922da58d40e5ddb792cd6fa43f1f0afb53 | 87 | 47/56 | 118.4197 |
| Same tests, flattened conditions | 09a54602f781b4bf84273e7dcfcd66407843c088 | 87 | 47/56 | 118.4197 |

Prior measurement is from 6d1c182 with byte-identical artifact code and native
test sources to 25c8230. All arms use native qa/crap/run.sh. Equal coverage
denominators after source changes do not establish identical branch identities.

In the affected block, maximum nested if depth falls from three to two (not
counting the two surrounding loops). Two copies of canonical insertion become
one, and else remains in both genuinely mutually exclusive classifications.
The global function CC and measured CRAP do not improve from this transformation
alone. No claim about overall Cognitive Complexity, agent review latency,
or model accuracy; those require independent measurement.

25 focused artifact tests PASS; 768 Python tests PASS, DEV_CHECK_PASS.
7,465 synthetic two-page ZIP cases (sequences of 0–4 messages, six identity/text
variants, all split positions) produce identical complete normalized artifacts
or identical exception class/message. Five paired targeted mutants killed in
each arm: anonymous counter, namespace collision, conflicting duplicate,
duplicate count, and lost provenance. Not exhaustive mutation testing or proof.

## Reproduce

Run qa/crap/run.sh in separate clean checkouts of each arm with fresh output
directories. Compare normalize_artifact in crap.json.
From the experimental branch root:

    python qa/crap/experiments/guard_clause_artifact.py a263719 09a5460

The harness compiles the two Git-sourced functions with identical unchanged
helpers from the experiment checkout and checks identical test sources.
It creates temporary synthetic archives only.

## Disposition

Flattening is locally justified by simpler control flow and one canonical
insertion site; eliminating else itself is not the objective. Both pilots
support a distinction between testing-driven CRAP reduction and structural
readability. Preserve separately from main pending acceptance. No deploy.
