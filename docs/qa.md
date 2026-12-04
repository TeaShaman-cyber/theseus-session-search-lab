# QA and verification

Session Search has one canonical repository-development gate:

```bash
./tools/dev/bootstrap-linters
./tools/dev/check
```

The gate composes existing checks rather than defining a second verification system.

## Verification layers

| Layer | Existing mechanism | Claim established |
| --- | --- | --- |
| Public repository contract / privacy | `python3 scripts/verify_repo.py` | Required public files and sanitized receipts exist; forbidden private/binary corpus artifacts and obvious secret patterns are not tracked. |
| Unit and regression behavior | `python3 -m unittest discover -s tests -p 'test_*.py'` | Artifact normalization, corpus ingest, provider adapters, retrieval, reconciliation, rebuild, and known regressions behave as encoded by tests. |
| Shell and workflow correctness | `python3 scripts/verify_shell_syntax.py --lint` | Native shell syntax, ShellCheck, actionlint (including inline shell steps), and advisory offline Zizmor; tracked shell scripts including extensionless entrypoints, tracked workflow YAML. |
| Python static correctness | `python3 scripts/verify_python_lint.py` | Ruff checks every tracked Python source/stub using an explicit correctness profile; mypy is required on session_search and scripts. Broader Ruff lint and format diagnostics remain advisory. |
| Generated property contracts | `tests/test_python_properties.py`, via the existing unittest discovery | Hypothesis exercises independent set/delta invariants and shrinks counterexamples; no external data or services. |
| Python parse/import sanity | `python3 -m compileall -q session_search scripts tests` | Tracked Python sources compile syntactically. |
| Patch hygiene | `git diff --check` | Current tracked/staged patch has no whitespace errors. |
| Live corpus authority/integrity | `python3 -m session_search.corpus verify --corpus <path>` | Accepted ledger and immutable artifacts are valid and the current SQLite/FTS projection derives from accepted artifact evidence. |
| Corpus evidence watermark | `python3 -m session_search.corpus status --corpus <path>` | Reports observed accepted/message watermarks and coverage/source counts; does **not** prove live-provider freshness. |
| Projection repair / equivalence | `python3 -m session_search.corpus rebuild --corpus <path>` | A fresh disposable projection can be regenerated from accepted artifacts and atomically replace the old projection only after verification. |

The live corpus commands operate on private evidence and therefore are not part of public CI. Public CI exercises the same contracts with synthetic fixtures.

## Shell and workflow QA contour

The canonical check requires ShellCheck 0.11.0, actionlint 1.7.12 and
Zizmor 1.30.1. Run
`tools/dev/bootstrap-linters` once for the pinned Linux x86_64 toolchain.
It verifies the release archive SHA-256 digests before installation, adapting
cookbook `06f7838c2d4429c993353eef1073351c6708dc67` rather than choosing new
versions. Default installation is under
`$HOME/.local/theseus-session-search/bin`; set
`THESEUS_SESSION_SEARCH_LINT_BIN` to an isolated directory when needed.
The hosted QA job uses this same bootstrap and endpoint. The audit checks
the actual tool versions and fails on missing tools, findings, or an empty
shell/workflow inventory.

The existing shebang-based syntax audit includes tracked extensionless
shell entrypoints. ShellCheck uses the cookbook warning threshold and
SC1090/SC1007 exclusions for standalone scripts; actionlint also checks
inline workflow shell with the pinned ShellCheck. Its optional ambient
Pyflakes integration is disabled for reproducibility (Python files are
checked by Ruff). Both .yml and .yaml workflow files are included from Git.
Zizmor uses the cookbook's hash-pinned wheel in
`requirements-workflow-security.txt`, installed in a temporary Python
virtual environment by the same bootstrap. The offline audit of `.github`
uses strict collection, no ambient configuration and no ignore rules.
Execution is required. High-severity findings (exit 14) block QA
(`ZIZMOR_HIGH_FINDINGS`); lower-severity finding exits 11–13 remain explicitly
advisory (`ZIZMOR_FINDINGS`), not PASS. Other nonzero exits fail the endpoint.
The initial regular-persona baseline was 23 reported findings (13 high,
9 medium, 1 informational). #451 pinned the remaining Actions references,
removing all 13 high findings. The CRAP measure and postgres jobs now disable
checkout credential persistence; seven medium and one informational findings
remain. The profile also reports 39 suppressed candidates.
Existing operational workflow findings remain open in #440; no workflow
permissions or deployment behavior were changed by this adoption.
No shfmt rewrite yet. Offline auditing is not a complete security guarantee.
The syntax-only audit remains available without the external linters for
isolated unittest and CRAP runs.

## Python QA contour

Install the pinned development requirements with Python 3.11:
`python -m pip install -r requirements-dev.txt`. The existing canonical
`tools/dev/check` and its hosted QA workflow use the same endpoint.
No separate test runner or additional hosted job is required.

The configuration transfers existing Theseus practice, not a new independent
toolchain: Repo Search at `901d57a` supplies the Ruff 0.16.8, mypy 2.3.1 and
Hypothesis 6.168.0 version pins, extended Ruff rules, mypy config and
deterministic property-test pattern; Observatory at `d038878` supplies the
check/format split; the shared cookbook at `06f7838` supplies the conservative
correctness-first policy. This repository uses its existing version-pinned
requirements and canonical CI, rather than copying platform-specific hash locks
or adding duplicate reusable jobs.

- **Required**: Ruff on every tracked `.py` and `.pyi` file from Git
  inventory, including tests, experiments, QA and Arcade code. The exact
  versioned profile is `ruff.toml`: Pyflakes (including unused locals F841),
  syntax errors, Pylint errors, selected comparison/exception errors and
  qualified Bugbear rules (including mutable defaults and duplicate exception
  handlers and explicit binding of loop variables in callbacks, B023), and
  explicit grouping of concatenated string literals in
  collections (ISC004), explicit adjacent-pair iteration (RUF007), intentional
  unused unpacking names (RUF059), the Python 3.11 UTC alias (UP017), and
  explicit exception chaining (B904) and explicit zip length policy (B905).
  Preserve causal exceptions where meaningful; explicitly suppress expected
  filesystem-collision context for immutable-record conflict diagnostics. Use strict pairing for equal rosters and
  explicit non-strict pairing only for intentional truncation (for example,
  candidate labels and partial experiment journals).
  F401 unused imports are required except for the one
  remaining legacy file, `scripts/verify_repo.py`, pending coordination with
  PR #58 (#440). The extended profile still reports that exception.
  No automatic fixes in the gate or mass formatting rewrites.
- **Advisory**: pinned Repo Search Ruff extended profile
  (`B904,B905,PT018,RUF005,SIM105` plus that version's defaults),
  and Ruff format check. Findings remain visible as `*_FINDINGS`, not PASS.
  Invocation failures fail the endpoint.
- **Required**: mypy on `session_search scripts` with the inherited
  `check_untyped_defs` / `ignore_missing_imports` configuration. The existing
  profile reached zero diagnostics; exit 1 now blocks QA, and execution
  errors remain distinct failures. This is not strict typing of all Python
  files: untyped definitions and missing third-party stubs limit assurance.
  No new ignores or blanket casts were added to reach zero diagnostics.
- **Required behavior**: Hypothesis property tests run through unittest with
  1000 examples per property, deterministic generation, no example database,
  and no wall-clock deadline. Existing example tests remain unchanged.
  The CRAP workflow's existing unittest coverage run includes these properties.

Initial adoption is tracked in #440. Broader Ruff rules, unused-code debt,
formatting findings should be narrowed and repaired in reviewed slices
before being made mandatory. Do not copy formatter output wholesale
into historical experiment code or substitute static diagnostics for tests.
A missing tool, empty source inventory or failed checker invocation is not
a passing result.

## Deployment/promotion claim boundary

A runtime promotion can be implemented by switching an external stable binding (for example `SESSION_SEARCH_CORPUS`, an explicit deployment path, or a symlink) from one versioned corpus candidate to another. The binding itself is not corpus authority and is not part of the repository's hidden defaults.

Readback after promotion should establish only the concrete deployment postconditions being claimed, such as the resolved target plus a bounded projection identity/count check. Those observations do **not** imply `VERIFIED`. The full `corpus verify` path is the mechanism that binds the current projection back to accepted ledger membership and immutable artifact bytes. If that stronger check is not run, is resource-blocked, or fails for an execution reason, report the promotion and verification states separately rather than collapsing them into one success label.

## Derived-state rule

`corpus.sqlite3` and FTS are disposable projections, never authority. A projection is not `VERIFIED` merely because SQLite integrity, row counts, and ledger metadata agree internally. Verification must bind the searchable semantic/provenance state back to the accepted ledger plus immutable artifact bytes.

Branch routing is derived state under the same rule. Projection schema `session-search-corpus-v2` stores one versioned artifact route per accepted artifact, preserving the accepted ledger `session_id` separately from the projected branch session. `verify` checks route membership/version and rebuild derivability; an old v1 projection reports reconciliation required until `rebuild` regenerates v2 from immutable accepted evidence.

This rule is regression-covered in `tests/test_corpus_store.py` and tracked by Issues #28 and #43.


## Federated serving implementation boundary

The supported federated serving implementation is the JavaScript router under `functions/router/`. The earlier Python helper `session_search/federation.py` was used during the synthetic #64 spike but had no live non-test consumer and was removed under #72 rather than maintained as a second parallel callback contract.

Do not reintroduce a separate Python federation implementation merely for symmetry. If a Python consumer is needed later, define one shared contract against the deployed router semantics instead of forking routing/filter behavior again. Historical #64 documentation that records the earlier canary remains valid as point-in-time evidence.

## Risk-based Codex review

Codex review is not a universal promotion gate. Ordinary low-risk PRs remain advisory and may be promoted while Codex is pending when the normal promotion conditions are otherwise satisfied. For protected verification/authority/permission/promotion/canonical-source/lifecycle/fail-closed boundaries, however, the repository now has a blocking exact-head workflow gate. Hosted QA, repository verification, review evidence, risk, scope, and the maintainer promotion decision remain separate claims.

For PRs that change verification, authority, permission, promotion, canonical-source, lifecycle, or another fail-closed safety boundary, use a bounded exact-head wait when Codex review is pending or stale after PR creation. `tools/pr/codex-review-wait.sh <pr-number> <expected-head> [timeout-seconds] [poll-seconds]` pins the promotion candidate explicitly and defaults to 120 seconds with a 10-second poll; the repository `review-gate` workflow currently supplies a 600-second bound with the same 10-second poll for protected PRs. If GitHub still reports an older PR head after a push, the helper reports `PENDING / pr-head-not-current` rather than accepting review evidence for the stale head. `CLEAN` and `FINDINGS` are both terminal evidence; the helper itself does not decide merge eligibility, while the protected workflow accepts only exact-head `CLEAN`. `PENDING` and `STALE` wait only to the configured bound and then return an explicit `TIMEOUT` disposition rather than holding the PR open indefinitely. The remaining deadline also bounds each in-flight status request; a slow GitHub request returns `TIMEOUT / status-request-timeout` instead of overrunning the advertised wait bound.

`FINDINGS` on the exact head must be explicitly reconciled before routine promotion: fix a confirmed in-scope defect, reject it with evidence, or move a valid out-of-scope concern to a narrow follow-up issue. A bounded timeout is visible evidence, not proof of cleanliness; if promotion still proceeds, any late finding must receive the same explicit reconciliation.

Use `tools/pr/codex-review-status.sh <pr-number>` for a one-shot exact-head advisory state as `PENDING`, `FINDINGS`, `CLEAN`, or `STALE`. Both status and wait helpers report evidence only and deliberately do not enforce merge eligibility.

### Risk-based workflow gate

`.github/workflows/review-gate.yml` turns the protected-boundary part of this policy into a repository check without making Codex universal merge authority. `scripts/review_gate_required.py` classifies the changed paths. Verification, review machinery, GitHub workflows, serving auth/router boundaries, corpus authority/reconciliation, and promotion/materialization paths require the exact-head Codex wait; ordinary product, test, and documentation changes do not by default. The classifier is intentionally conservative and path-based rather than pretending to infer semantic risk from a diff.

For protected changes, the workflow runs the existing `codex-review-wait.sh` against the PR head and accepts only terminal `CLEAN`. Exact-head `FINDINGS`, timeout, `PENDING`, `STALE`, an older-head receipt, or an unexpected state fail the workflow. The review job checks out the base branch before invoking the helper so a PR cannot weaken the trusted review parser/wait logic that judges that same PR.

### Historical CI analysis on demand

Use historical analytics only for a concrete historical question (recurring
failures, duration, cost or quality trends), not as a routine pre-merge step.
GitHub Actions remains the exact-head CI authority; use the authorized GitHub
API for current and historical CI records, with local DuckDB analysis when useful.

The `sessionsearch` GitHub Warehouse source in PostHog project `649512` was paused
under #401. Its imported history is retained as a dated, derived snapshot and
may be consulted when useful, with explicit freshness and coverage limitations.
It is not a merge authority. No routine PostHog query or receipt is required.
Do not infer incident recovery from failure-to-green pairs without checking
whether the failure was expected (#256). Do not bridge OAuth/API keys into CI.
The existing semantic-event lane (#285) and all actual QA/review gates are unchanged.

## Adding QA

Prefer extending an existing layer before adding another checker:

1. product behavior or a reproduced bug -> add a focused test under `tests/`;
2. public repository/privacy invariant -> extend `scripts/verify_repo.py`;
3. generic mechanical pre-review check -> add it to `tools/dev/check`;
4. private/live-corpus acceptance -> use `session_search.corpus verify` / `rebuild` and record only sanitized receipts or conclusions publicly.

An unrun or uncovered check is `UNKNOWN`, never PASS. Search results, SQLite state, CI status, and receipt existence do not independently grant authority beyond the claim each layer verifies.

## Currentness boundary

Session coverage, corpus freshness, and live-provider completeness are different claims. A `COMPLETE_EXPOSED_CONVERSATION` session can still live inside a corpus whose newest accepted capture is old. Conversely, a recently accepted partial capture does not prove complete history.

Without an authoritative acquisition/source watermark, `corpus status` must report `UNKNOWN_WITHOUT_SOURCE_WATERMARK`; wall-clock age alone is not enough to label an archive `CURRENT` or `STALE`.

## Spec-Driven Development review boundary

Canonical Spec D artifacts are authority-bearing inputs to later implementation,
not ordinary narrative documentation. The risk classifier therefore requires an
exact-head Codex review when a PR changes any of these paths:

- root CAPABILITY_MAP.md or CAPABILITY_MAP-*.md;
- root SPEC-*.md;
- tasks/plan.md;
- tasks/todo.md.

This is intentionally narrower than docs/**: ordinary explanatory
documentation remains low-risk unless protected by another rule. The workflow
loads scripts/review_gate_required.py from the PR base branch when available,
so a PR cannot weaken or redefine its own review requirement.

A green review-gate job means exact-head Codex review only when classification
returned required=true. When classification returns required=false, the job
means only that the protected boundary was not touched. Codex quota exhaustion,
timeout, or incomplete review on a required path is BLOCKED, never PASS.


### Alternative exact-head review fallback

Codex remains the first review route. A Codex CLEAN result passes directly and
Codex FINDINGS always block; findings are never overridden by another model.

If Codex reports provider failure or the bounded wait times out, the gate may
accept a versioned alternative-review-state:v1 receipt from an OWNER-associated
GitHub comment on the exact PR head. The receipt is accepted only when it binds
the exact head SHA and records at least two distinct provider-route/model
identities, every verdict is CLEAN, and every model-result digest is a valid
SHA-256. A stale, malformed, single-reviewer, duplicate-reviewer, untrusted, or
FINDINGS receipt remains blocking.

The receipt is an operator attestation of reviews performed through governed
model integrations; GitHub Actions receives no provider API keys. Prompts,
private corpus content, credentials, database URLs, Drive IDs, and provider
secrets must not be embedded in the public receipt.

## Advisory CodeRabbit pilot (#487)

CodeRabbit supplements, rather than replaces, the canonical QA and risk-based Codex review. The versioned V3 configuration in `.coderabbit.yaml` enables review diagnostics, retains the chill profile and disables automatic approval. Scoped instructions in `.coderabbit/instructions/` reuse AGENTS.md and the existing QA and CRAP contracts. No new required gate is introduced.

Use the actual reviewed commit SHA when attributing findings. A skipped, limited, failed, stale or unknown review is not clean review evidence. Record validated findings separately from model suggestions; compare against existing Codex and deterministic QA on comparable changes. CRAP remains measured and advisory, not a model-generated estimate. See [research #150](https://github.com/TeaShaman-cyber/theseus-research/issues/150) for operator access and OSS constraints. Revert this configuration to roll back the pilot.

### Advisory behavior evidence check (#495)

The V3 directory check `.coderabbit/pre-merge-checks/behavior-evidence.md` evaluates whether repository-visible test assertions support changed identity/provenance, failure/partial/stale outcomes and resource-bound contracts, including review status and bounded-wait helpers in `tools/pr/`. Existing tests may suffice. It reports warnings or inconclusive evidence in the CodeRabbit walkthrough, not a required platform check. A pass establishes only the model's assessment of visible assertions, not test execution, complete coverage or promotion eligibility. Synthetic calibration #492 established three simple outcomes, not production accuracy. Roll back by removing or disabling this document.
