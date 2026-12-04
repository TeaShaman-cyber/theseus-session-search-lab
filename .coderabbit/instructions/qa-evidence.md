---
id: session-search-qa-evidence
name: QA and change-risk evidence
paths:
  - "tests/**"
  - "qa/**"
  - "tools/**"
  - ".github/workflows/**"
  - "session_search/**"
  - "functions/**"
  - "sql/**"
---
Follow AGENTS.md, docs/qa.md and qa/crap/README.md. Review the adequacy of the actual tests and evidence for changed behavior.

- Look for missing regression tests of failure paths, boundary cases and contract changes. Do not equate passing tests with complete coverage.
- CRAP is measured by existing QA, not estimated by the reviewer. Treat missing coverage as unknown; compare scores only at compatible revisions, tool versions and coverage kinds. Do not impose a new score threshold.
- Sonar and CRAP reuse measured coverage. Flag mismatched source revisions, changed measurement denominators or unsupported conclusions, not merely high scores.
- Prefer existing deterministic checks over new overlapping checks. Preserve current required CI and risk-based Codex review; CodeRabbit is advisory.
- Give actionable findings with evidence and explain any uncertainty. Do not infer exact-head review completion from a green status alone.
