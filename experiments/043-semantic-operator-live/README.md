# Experiment 043 — live semantic operator CLI

Issue #427. Synthetic-only exercise of the exact source commit
1de71bae3f71ee2af2fd13b33aed6f2633683846.

The probe invokes the actual operator CLI in separate Python processes, with
a temporary accepted corpus and private receipt directory. It uses pinned
offline USER2 for the first generation, then the same qualified encoder behind
the authenticated loopback HTTP application for the refresh. Qdrant is the
existing lab through its provider proxy, not a new cloud resource.

Observed: 9 initial distinct texts encoded, then 2 new / 9 reused across
12 occurrences, then 0 encoded / 11 reused on replay with another batch size.
The loopback HTTP and direct service fixture returned identical FP32 vectors.
Both READY receipts survived replay unchanged (bytes and mtime); status moved
UNREADY -> READY at each generation boundary. Exact physical count was 11.
The temporary collection was removed and inventory restored to its prior empty
state. No private corpus data, permanent credential, Azure workload or serving
activation was involved.

Reproduce from the source worktree with a verified pinned USER2 environment and
the existing OpenTelemetry API dependency on PYTHONPATH:
python experiments/043-semantic-operator-live/probe.py /path/to/verified/model

The probe uses a uniquely scoped, pre-existing-lab test collection name and
refuses to proceed if that name already exists. The result is a synthetic
operator smoke, not an assertion of live-provider source freshness or actual
cloud billing.

Recheck: after transport and receipt-directory hardening, the same smoke was repeated on f9a23643637f8a8b714491da49cea88ab1e2dee8. See recheck/ for exact source identity, probe and result. The collection inventory again returned to its prior empty state.

Recheck 2: repeated on exact source 1b0779197abf040d49da84504de12282a7a168d7, after syncing current main 5bf23cd and tightening receipt ancestor ownership. See recheck-2/ for reproducible probe and receipt. Synthetic only, inventory restored.
