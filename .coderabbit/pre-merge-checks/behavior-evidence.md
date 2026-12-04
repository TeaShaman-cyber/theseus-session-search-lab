---
id: behavior-evidence
name: Changed behavior test evidence
mode: warning
report: coderabbit
paths:
  - "session_search/**/*.py"
  - "functions/**"
  - "sql/**"
  - "tools/pr/**"
---
Using the reviewed diff and repository-visible code and tests, identify changed identity/provenance semantics, partial/stale/error outcomes or resource bounds. Focus on material changes to these contracts, not formatting, refactoring alone or all possible test gaps.

For each material change, inspect relevant existing or changed tests and their assertions. A test need not be newly added if existing assertions cover the changed contract. Do not equate test existence with execution or complete coverage.

- Passed: no material change in this scope, or relevant assertions support each identified changed contract. State which case applies and cite paths.
- Failed (reported as Warning): an identified changed contract has a concrete missing or contradictory assertion, supported by inspected code and tests. Cite the changed behavior and the test gap.
- Inconclusive: the diff, relevant contract, or test evidence cannot be established. Explain what is missing; do not infer a failure from inaccessible evidence.

This is advisory review of repository-visible evidence, not CI attestation, a CRAP score or a promotion decision. Do not require access to PR comments, runtime data or external services. Preserve canonical QA and risk-based Codex review.
