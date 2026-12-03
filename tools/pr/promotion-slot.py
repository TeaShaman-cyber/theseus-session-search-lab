#!/usr/bin/env python3
"""Cooperative promotion slot: append-only Git records, not merge authority."""
import argparse
import json
import os
import re
import subprocess
import sys
import uuid

REF = "refs/heads/coordination/promotion-main"
RECORD = "slot.json"
SHA = re.compile(r"[0-9a-f]{40}")


class SlotError(Exception):
    pass


def git(*args, data=None, allowed=(0,)):
    try:
        proc = subprocess.run(
            ["git", *args], input=data, capture_output=True, text=True,
            timeout=30, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        raise SlotError("GIT_UNAVAILABLE_OR_TIMEOUT") from None
    if proc.returncode not in allowed:
        raise SlotError("GIT_OPERATION_FAILED")
    return proc.returncode, proc.stdout.strip()


def sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def output(*args, data=None):
    return git(*args, data=data)[1]


def tip():
    rc, listing = git("ls-remote", "--exit-code", "--refs", "origin", REF,
                      allowed=(0, 2))
    if rc == 2 and not listing:
        return None
    parts = listing.split()
    if rc != 0 or len(parts) != 2 or not sha(parts[0]) or parts[1] != REF:
        raise SlotError("SLOT_REF_UNKNOWN")
    revision = parts[0]
    # Fetch only into object storage, not a local coordination branch.
    git("fetch", "--no-tags", "--no-write-fetch-head", "--refmap=", "origin", revision)
    if output("cat-file", "-t", revision) != "commit":
        raise SlotError("SLOT_RECORD_INVALID")
    return revision


def record_at(revision):
    try:
        record = json.loads(output("show", f"{revision}:{RECORD}"))
        if not isinstance(record, dict) or type(record.get("schema")) is not int or record["schema"] != 1:
            raise ValueError
        state = record.get("state")
        common = {"schema", "state", "nonce"}
        if not isinstance(record.get("nonce"), str) or not re.fullmatch(
            r"[0-9a-f]{32}", record["nonce"]
        ):
            raise ValueError
        if state == "CLAIMED":
            if set(record) != common | {"pr", "head", "base"}:
                raise ValueError
            if type(record["pr"]) is not int or record["pr"] <= 0:
                raise ValueError
            if not (sha(record["head"]) and sha(record["base"])):
                raise ValueError
        elif state == "FREE":
            if set(record) != common | {"released_claim"} or not sha(record["released_claim"]):
                raise ValueError
        else:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise SlotError("SLOT_RECORD_INVALID") from None
    return record


def state():
    revision = tip()
    if revision is None:
        return {"state": "FREE", "revision": None}
    record = record_at(revision)
    parents = output("rev-list", "--parents", "-n", "1", revision).split()[1:]
    if record["state"] == "FREE":
        if parents != [record["released_claim"]]:
            raise SlotError("SLOT_HISTORY_INVALID")
        if record_at(parents[0])["state"] != "CLAIMED":
            raise SlotError("SLOT_HISTORY_INVALID")
    elif parents and (len(parents) != 1 or record_at(parents[0])["state"] != "FREE"):
        raise SlotError("SLOT_HISTORY_INVALID")
    return {**record, "revision": revision}


def append(previous, record):
    record = {"schema": 1, "nonce": uuid.uuid4().hex, **record}
    blob = output("hash-object", "-w", "--stdin",
                  data=json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
    tree = output("mktree", data=f"100644 blob {blob}\t{RECORD}\n")
    parent = previous["revision"]
    parents = ["-p", parent] if parent else []
    candidate = output("commit-tree", tree, *parents,
                       data="Promotion slot: " + record["state"] + "\n")
    # The explicit lease is CAS, including the absent-ref case. The new
    # commit is a child of the observed tip, never a history rewrite.
    try:
        git("push", "--porcelain", "--no-follow-tags", f"--force-with-lease={REF}:{parent or ''}",
            "origin", f"{candidate}:{REF}")
    except SlotError:
        # A transport failure may happen after remote acceptance. No retry.
        pass
    observed = state()
    if observed["revision"] != candidate:
        raise SlotError("SLOT_NOT_ACQUIRED_OR_WRITE_UNCONFIRMED")
    return observed


def claim(pr, head, base):
    if pr <= 0 or not sha(head) or not sha(base):
        raise SlotError("CLAIM_ARGUMENT_INVALID")
    previous = state()
    if previous["state"] != "FREE":
        raise SlotError("SLOT_ALREADY_CLAIMED")
    return append(previous, {"state": "CLAIMED", "pr": pr, "head": head, "base": base})


def release(revision):
    if not sha(revision):
        raise SlotError("CLAIM_REVISION_INVALID")
    previous = state()
    if previous["state"] != "CLAIMED" or previous["revision"] != revision:
        raise SlotError("CLAIM_NOT_CURRENT")
    return append(previous, {"state": "FREE", "released_claim": revision})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    acquire = commands.add_parser("claim")
    acquire.add_argument("pr", type=int)
    acquire.add_argument("head")
    acquire.add_argument("base")
    relinquish = commands.add_parser("release")
    relinquish.add_argument("revision")
    args = parser.parse_args()
    try:
        if args.command == "status":
            result = state()
        elif args.command == "claim":
            result = claim(args.pr, args.head, args.base)
        else:
            result = release(args.revision)
    except SlotError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
