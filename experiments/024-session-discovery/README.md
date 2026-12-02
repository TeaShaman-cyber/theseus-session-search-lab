# Session discovery and bounded navigation (#395)

Retrospective diagnostic on the frozen 019 grouped CLI archive, scope not
provided. 39 accepted occurrences / 36 distinct texts in ten synthetic sessions,
16 positive bilingual queries and two controls. Same-author data and previously
observed retrieval, not independent historical qualification. Source fixture
SHA256 23921124ecf027b2912cebad1e6272d95cc1bce185cc0652868ef1ec628492d4;
019 result SHA256 21ae9031607c974ce45546580c36100bd63f9c0038b2f1a8c3a28d464b2a4128
matches original manifest. All occurrences checked against rebuilt native corpus
and independent session_read. No model or provider requests.

Each retrieval arm (natural recall, authored lexical anchor, archived BGE-M3)
compares its original candidate groups with native read_session of first-ranked
occurrence session, or top 1/2 sessions ranked by sum of reciprocal group ranks.
One distinct text votes once per session, not once per occurrence; ties broken
by session ID only for navigation, never as authority. Browse at most five
messages per session from beginning; round-robin across two sessions, exact
text grouping preserves selected occurrences. Every output uses the same
five-group and 4096-byte serialized UTF-8 packet cap (text and session/message
IDs); whole groups only. Initial search and browse transport costs are not
included in final packet bytes. The browse calls are logical native invocations,
not measured remote latency. Partial/stale/unknown coverage injected in unit
tests, not verified live failures. All selection is candidate-only; empty
results never establish absence.

| Arm | Positive IDs /32 | Complete /16 | Noise groups | Serialized final bytes | Browse calls |
|---|---:|---:|---:|---:|---:|
| recall direct | 7 | 1 | 44 | 8695 | 0 |
| recall first / vote1 | 8 | 4 | 39 | 7789 | 13 |
| recall vote2 | 8 | 4 | 55 | 10814 | 25 |
| authored anchor direct | 26 | 10 | 6 | 5738 | 0 |
| authored anchor first / vote1 | 32 | 16 | 16 | 7908 | 16 |
| authored anchor vote2 | 32 | 16 | 32 | 11340 | 24 |
| BGE-M3 direct | 23 | 7 | 57 | 13554 | 0 |
| BGE-M3 first / vote1 | 26 | 13 | 22 | 7788 | 16 |
| BGE-M3 vote2 | 30 | 15 | 50 | 13168 | 32 |

BGE-M3 one-session browse reduces final serialized bytes by 42.54%, not total
transport or model token usage. Two-session browse recovers ranking-en and
conflict-en but increases noise and still misses revision-en, where correct
revision-b was originally fourth and is lost by both browse choices. In exact
control first occurrence belongs to duplicate session; vote1 recovers both
lease witnesses while first occurrence browse loses both. Thus identical-text
occurrence accounting matters even though first/vote1 aggregate positive
metrics are identical. Absent controls: recall direct 1 group vs browse3;
BGE-M3 direct and all browse arms 5; authored anchors zero. No absence claim.
Authored anchor is oracle-assisted, not measured blind planner.

Decision KEEP native bounded browse as a candidate operation; DEFER custom
session ranker, reject unconditional replacement of existing evidence. Preserve
candidate provenance and ask/abstain when intended scope remains unresolved.
Next compare evidence-preserving expansion against direct native agent planning
on genuinely independent tasks with long/mixed sessions and matched actual
context/transport budgets; measure scope resolution separately from relation
classification. No production changes.

Replay: python3 -B experiments/024-session-discovery/discovery_probe.py
