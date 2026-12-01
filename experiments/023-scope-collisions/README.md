# Scope collisions (#395)

New same-author synthetic adversarial fixture frozen before execution. Six
positive cases (reused IDs, swapped fields, quoted old IDs, exact duplicate
text in distinct sessions, global top8 starvation, Russian inflection), one
missing evidence and three stale/partial/unresolved controls. Ten independently
built local SQLite corpora through existing accepted-artifact ingestion and
verify_corpus. Source text independently read back through session_read.
Fixture SHA256 c0772749dcc56ffeea89d3585ed1d7b2bdc86813ff679ba1b7820fd3fbc60319.

Scope is explicitly supplied by caller: exact synthetic session ID, component,
generation; generation/coverage metadata is a fixture oracle, not inferred from
source text or live federated catalog. The direct baseline has identical scope
information. Literal 022 comparator checks tokens of query in global recall
top8; no typed identity. Typed postfilter checks authoritative fixture session
identity after global top8. Native prefilter invokes existing
search_corpus_flat with session_id BEFORE bounded ranking. Direct browse uses
existing read_session limit3/max_chars16000. All output capped at three rows.
No embedding/translation calls, production schema or routing change.

| Arm | Complete positive packets | Wrong-scope candidates when scope verified | Unresolved/stale/partial candidates | Positive text bytes | Missing-evidence candidates |
|---|---:|---:|---:|---:|---:|
| literal | 0/6 | 14 | 5 | 1081 | 1 |
| typed postfilter | 5/6 | 0 | 0 | 572 | 0 |
| native scoped recall | 6/6 | 0 | 0 | 663 | 0 |
| direct session browse | 6/6 | 0 | 0 | 663 | 1 |

In starvation case ten other sessions crowd the bounded global candidate
window; postfilter cannot recover missing rows, prefilter recovers both.
Identical text groups retain two cross-session occurrence groups; scoped read
retains correct message IDs rather than trusting representative text identity.
All returned rows match independent source readback. Missing-evidence scope
has an unrelated housekeeping record: direct browse returns it, scoped lexical
returns no candidate. Neither implies absence. All statuses are discovery only,
relation/sufficiency remain UNADJUDICATED. Stale and partial states injected,
not verified live failures. No claim of independent adjudication or comparable
latency; known exact scope and short sessions strongly favor native baselines.

Decision: reject literal tokens as an authority gate. Prefer existing native
session-scoped operations before ranking when identity is independently known.
No new router/service justified by this diagnostic; helper should resolve or
request scope and recommend native operation, not duplicate its implementation.
Next: independent tasks with no session ID, ambiguous scope resolution and
bounded browsing, actual accepted generation/currentness, strongest agent
planning baseline and downstream sufficiency at matched context budget.

Replay: python3 -B experiments/023-scope-collisions/scope_probe.py
