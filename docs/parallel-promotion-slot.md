# Cooperative Git promotion slot (#434)

Research, branch edits, local QA and provisional review remain parallel.
Only final integration into main is serialized. The pilot borrows the atomic
claim principle from Dobryakov's agent-coordination playbook (Google A2A
over shared Git); it is not an A2A implementation or a merge authority.

Use the same canonical repository origin and one worktree per active task.
Do not modify another task's worktree/branch without an explicit handoff.
Record ownership and handoff in the covering issue.

## Pilot protocol

The tool is stdlib Python plus Git. It updates only
`refs/heads/coordination/promotion-main`, a dedicated append-only history
of minimal coordination records; no application files or secrets are in
that ref. It never merges a PR or changes branch protection, review gates
or permissions.

Before the pilot is accepted, run only against isolated synthetic repositories.
After acceptance, participating agents must use the same canonical ref.
An empty ref is FREE only after a successful authoritative absence check;
transport errors and malformed records are not FREE.

1. Complete branch work and cheap QA without claiming the slot. Check
   other open PRs and their covering issues.
2. Before final base sync, CI/review and merge, obtain the exact current PR
   head and main SHA and run:

       python3 tools/pr/promotion-slot.py status
       python3 tools/pr/promotion-slot.py claim PR_NUMBER HEAD_SHA BASE_SHA

   A successful claim returns a revision. Keep that revision in the covering
   issue or recover it with status after an interrupted chat. A claim records
   the starting candidate, not an accepted or immutable future merge head.
   Another agent's CLAIMED state means no final integration attempt by us.
3. Within a bounded integration attempt, refresh main, synchronize the
   branch, run the existing required QA/CI/review, and re-check the exact
   current PR head, base and slot revision before any permitted merge.
   Changes to either head or base invalidate mismatched review/QA evidence.
   The slot itself does not authorize promotion.
4. After the attempt (success, failure or pending beyond the chosen bound),
   reconcile any ambiguous in-flight mutation before releasing the slot:

       python3 tools/pr/promotion-slot.py release CLAIM_REVISION

   Confirm status, and record the disposition in the covering issue.
   Release is an explicit append, not branch deletion. Never release a
   different agent's active claim or assume age means the owner has stopped.
   If a chat dies, the claim remains recoverable in Git; verify that its
   former integration attempt has stopped before explicitly releasing it.
   No TTL takeover, forced unlock or silent retry is implemented.

The claim/release operation compares the exact remote tip with an explicit
Git lease; the proposed commit is a child of that observed tip (or the
unique initial claim), not a rewrite. A fresh nonce distinguishes concurrent
attempts for the same PR. A second client cannot overwrite the winning claim
or release a later claim using an old revision. Ambiguous writes require
readback; they are not retried blindly.

## Boundaries

This is a cooperative protocol, not an access-control mechanism. An agent
that merges directly outside the protocol can still move main. An agent
with repository write access can misuse the coordination ref. The revision
is a correlation value, not a credential. Never put tokens, private source
data or model output in these records. Only Git metadata and PR identity
are recorded. If the slot ref is malformed or unreachable, report BLOCKED;
do not repair it by rewriting or deleting it.

Do not turn this pilot into a mandatory new CI gate, install a server,
change provider credentials, or change the project's promotion authority.
Use #434 to record adoption and observed failure/recovery evidence.
