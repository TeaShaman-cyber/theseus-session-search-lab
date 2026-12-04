# Advisory change-risk measurement (#351)

The workflow reports CRAP without enforcing a score threshold or changing canonical QA.
Python and JavaScript use the existing native test suites. The Python report covers tracked
Python files under both session_search/ and scripts/. Python subprocess coverage is
enabled; Node uses native V8 LCOV. Exact relative paths bind coverage to tracked sources.
The report records per-unit line span, coverage kind, measured numerator/denominator,
complexity, score and missing-evidence reason. Branch coverage is preferred; line coverage
is an explicit fallback, not branch or basis-path coverage. Crapper includes nested
functions in some enclosing units; this is not an independent inner-function score.

PostgreSQL runs separately using a pinned disposable PostgreSQL 17.12 image and pinned
plpgsql_check 2.11.1 package. This matches the upstream major/minor observed by
read-only SHOW server_version on the Neon green ChatGPT shard on 2026-12-04
(17.12, Neon build 82f091e); the official container is not the Neon build.
The harness checks server_version_num=170012 after package installation.
Historical PG16.16 receipts remain distinct, not like-for-like coverage or
performance evidence. Package installation needs network; no ports are published, and
the container is disconnected before migrations and synthetic tests. No Neon connection
or corpus is used. The SQL smoke checks a known branch calibration, migration replay,
generation lifecycle, grouped search, bounded pagination and reader denial.
The resulting **procedural** CRAP uses pglast control-flow constructs, not embedded SQL
expression complexity or query plans. It is not directly comparable to Python/JS CRAP.
Unprofiled routines and SQL-language routines are UNKNOWN, not 0% or 100%.
Current SQL profiling is narrow and separate from the JS integration session.
The PostgreSQL job additionally runs native JS tests alone and combined with a real
router/shard integration using a locked QA-only pg driver and a private Unix socket.
It compares same-source units, suppressing score deltas when the measured denominator
or coverage kind or per-line point population changes. V8 branch identities are not
stable across runs; even matched counts do not prove identical branch identities or
that the integration alone caused a score delta. This is not a test of the hosted Neon HTTP transport.
Profiling coverage is a fraction, not measured basis-path coverage.

The same disposable PostgreSQL job also runs the synthetic target-projection
reference (#359). It builds a verified bundle from five synthetic sessions,
loads ten searchable messages in reverse physical order, and commits them as
BUILDING. A separate read-only REPEATABLE READ transaction reads exact rows
with explicit C collation and double-precision timestamp round trips. It
compares both typed rows and the canonical source projection SHA-256, with
two in-memory negative controls. Python only prepares and compares synthetic
data; the enclosing harness owns the existing psql execution. Intermediate
files stay in its private temporary directory. The aggregate artifact is
`target-projection-reference.json`. This small reference is not the hosted
Arcade loader, a full-size streaming benchmark, a READY transition, or proof
of a live target's contents. It does not bind the read snapshot atomically to
a later promotion. No production privilege, lifecycle or gate is changed.

The existing PostgreSQL job also replays the prior local scalar encoding
sample (#359, seed 359, 6193 finite binary64 values). It verifies exact bits
and measures native JSON and suffix-normalized JSON equality with Python.
Only aggregate results are retained in `postgres-encoding-reference.json`;
no database data or new CI job is involved. Prior local PG16 sealing and
timing studies remain preliminary; they are not qualified by this replay.

The generic lifecycle representation reference compares an explicit SEALED
state with BUILDING plus a completion marker on identical transition cases.
The independent expected outcomes include unfinished, mismatched and
wrong-target acceptance, repeated operations and transaction rollback.
Only the aggregate `sealed-lifecycle-reference.json` is retained. The marker
preserves the existing BUILDING label, but neither alternative is a selected
schema or a qualified authority/concurrency protocol. This reference does
not validate actual digests (the separate typed projection reference does)
or the behavior of deployed loaders. The successful harness also verifies
that its exact anonymous data volume was retired, not just its container.

The same reference exercises a generic temporary-table one-way completion
marker and row guard. Ordinary changes before completion work; late insert,
update, delete and reopening are rejected, with exact retained content and
an independent writable candidate checked. The migration-derived loader,
READY, activation and reader capability matrix is also checked without
altering grants. This does not qualify a production seal function, actual
login membership, privileged owner behavior or concurrent writers. In
particular, closure authority still needs an explicit design decision.




Reproduce with Python 3.11, Node 22, Docker:
```sh
python -m pip install -r requirements-dev.txt -r qa/crap/requirements.txt
npm ci --prefix functions --ignore-scripts --no-audit --no-fund
qa/crap/run.sh /tmp/session-crap-report
npm ci --prefix qa/crap --ignore-scripts --no-audit --no-fund
qa/crap/postgres.sh /tmp/session-crap-pg-report
```

Use a new output directory. Compare exact source revisions and identical methodology;
changed denominators and tool versions must not be interpreted as like-for-like changes.
The report is a prioritization signal, not a substitute for mutation or contract testing.
No score-based merge gate is introduced.

### SonarQube Cloud advisory

Reuse the exact Python and JavaScript coverage data produced by the existing
measure job. Python Cobertura and normalized JS LCOV are exported alongside
the original CRAP inputs, without running tests again. Validate the tracked
file inventory and keep coverage exclusions explicit; static analysis is
not disabled for unmeasured files. PR coverage is measured on the existing
merge commit; scan the actual head only if the trees match. Otherwise fail
the advisory step rather than attach mismatched coverage. No required QA
or review gate is weakened.

Follow Repo Search and TPFan: repository-scoped SONAR_CI_ENABLED=true,
automatic Sonar analysis disabled for this project only, GitHub OIDC
project-scoped ephemeral token via pinned SonarSource auth action. No
stored SONAR_TOKEN. Same-repository PRs only; no pull_request_target.
To roll back, disable the variable first, then re-enable automatic
analysis on this project. Do not change organization defaults.
