---
id: session-search-behavior
name: Session Search behavior and evidence
paths:
  - "session_search/**"
  - "functions/**"
  - "scripts/**"
  - "sql/**"
---
Use AGENTS.md and docs/qa.md as the engineering baseline. Focus on changed behavior rather than repeating existing lint findings.

- Check preservation of message, session and branch identity, provenance and accepted-artifact authority.
- Distinguish derived index state from canonical evidence. A successful write, matching counts or a green check is not independent verification.
- Check empty, partial, stale and unavailable results, error propagation, bounded retries, pagination and resource limits where the change affects them.
- Prefer deterministic processing when it meets the contract; flag unnecessary model dependency with a concrete consequence.
- Prefer guard clauses and linear control flow where behavior is preserved. Do not prescribe removal of else/elif or function splitting solely to improve a metric.
- Report a concrete changed location, violated invariant and evidence or reproducible counterexample. Label missing evidence explicitly rather than claiming a defect without support.
