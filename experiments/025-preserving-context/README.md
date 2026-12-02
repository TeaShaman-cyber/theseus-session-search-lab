# Preserving context on long mixed sessions (#395)

New same-author synthetic fixture, frozen before execution. Six conversations,
42 messages each (252 occurrences), 12 bilingual positive queries on six
cases, two absent controls. Topic headings and neutral notes, near/distant
witnesses, one cross-session witness pair, verbatim copies in other sessions.
Fixture SHA256 2a8185f2bf30456e865d05f26dd2317a5676676314d28230b6222187dff0401a.
Existing native accepted-corpus ingest, verify_corpus, grouped recall and
session_read; source identities/text independently verified through full
session readback. No model calls, private data, production or schema changes.

Every arm starts with one global native recall top5; seed is the first three
admitted distinct-text groups. Select up to two sessions by the 024 ranker
on first three global groups. Compare direct5, seed3, replacement by first
page, hit-local page (start at hit ordinal minus one), scoped recall, and
seed-preserving extension by near/scoped candidates. Round robin across
selected sessions; each additional read/search at most five groups/messages.
Final cap 5 groups / 4096 serialized UTF-8 bytes including session/message
IDs. Preservation applies to admitted seed3, NOT all global top5. Same-text
occurrences merged only if the resulting packet fits; oversized initial seed
refused. No claim that every retained candidate is relevant or sufficient.
Intermediate bytes count compact serialized operation outputs, not full
network transport or actual model context. Calls are native operations,
not model requests. No latency or token measurements.

| Arm | Complete /12 | IDs /24 | Noise | Final bytes | Calls | Intermediate bytes | Seed occurrences lost |
|---|---:|---:|---:|---:|---:|---:|---:|
| seed3 | 11 | 23 | 13 | 5704 | 12 | 6825 | 0 |
| direct5 | 11 | 23 | 20 | 6825 | 12 | 6825 | 0 |
| replace first | 0 | 0 | 60 | 8852 | 36 | 25393 | 39 |
| replace near | 0 | 8 | 52 | 9377 | 36 | 22169 | 24 |
| replace scoped | 10 | 22 | 28 | 8088 | 36 | 17245 | 6 |
| preserve near | 11 | 23 | 37 | 9553 | 36 | 22169 | 0 |
| preserve scoped | 11 | 23 | 29 | 8421 | 36 | 17245 | 0 |

No expansion arm improves the strong global baseline. All preservation arms
retain admitted seed occurrences but add irrelevant material. Absent controls
remain noisy (direct5 3 groups, preserve near 5, preserve scoped 4). No-hit
or missing witness is not absence. The sole missing positive quota-ru is
not a pure language/retrieval failure: post-hoc scoped native query in the
correct session DOES return quota-b at rank4. Interleaving and two free
packet slots discard it; a manually authored short English anchor places
quota-b second. This is diagnostic only, not a measured autonomous planner
or translator arm. A cross-session quote shares identical text with quota-a;
source identity must remain attached. Long but highly regular filler and
explicit shared English terms favor lexical recall; cannot generalize to
historical or semantic retrieval performance.

Decision KEEP seed-preservation invariant for admitted candidates, DEFER
unconditional expansion and custom navigation machinery. Distinguish search
miss from packet selection loss; next evaluate budget-aware evidence selection
with genuine unseen tasks and non-oracle planning, compare simple scoped
query reformulation before adding more calls. No production changes.
Replay: python3 -B experiments/025-preserving-context/preserving_probe.py
