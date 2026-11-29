"""Synthetic-only hybrid reference. No production intake or permission."""
from contextlib import closing
import sqlite3

from session_search import corpus_store as c
from session_search.branch_routing import build_official_families, route_artifact
from scoped_projection_reference import affected_scope, replay_scope


def plain(artifact):
    return artifact.source_adapter == "chatgpt-export" and all(
        m.message_id is not None and m.content_type == "text"
        and m.projection_source_canonical_sha256 is None for m in artifact.messages
    )


def matches_rows(conn, artifact, route):
    if not plain(artifact):
        return False
    for m in artifact.messages:
        row = conn.execute("""
            SELECT role,content_type,search_class,create_time,provider_order,text,
                   canonical_message_sha256,local_identity
            FROM messages WHERE session_id=? AND message_id=?
        """, (route.projected_session_id, m.message_id)).fetchone()
        if row != (m.role, m.content_type, m.search_class, m.create_time,
                   m.provider_order, m.text, m.canonical_message_sha256,
                   "id:" + m.message_id):
            return False
    # Empty artifact still needs an existing accepted/projected session.
    return all(conn.execute("SELECT 1 FROM sessions WHERE session_id=?", (sid,)).fetchone()
               for sid in (route.accepted_session_id, route.projected_session_id))


def hybrid_replay(paths, baseline, target, prior, current, old, new):
    """Frozen verified synthetic baseline and independently planned routes only."""
    _check_inputs(target, prior, current, old, new)
    _, affected = affected_scope(old, new)
    additions = current.keys() - prior.keys()
    bad = {sha for sha in old if old[sha] != new[sha]}
    # Inspect old evidence too: existing linked multimodal lineage may make
    # insertion order significant even when a new plain message matches.
    for sha in sorted(affected & prior.keys()):
        if not plain(c._normalize_accepted_entry(paths, sha, prior[sha])):
            bad.add(sha)
    with closing(sqlite3.connect(baseline)) as conn:
        for sha in sorted(additions):
            artifact = c._normalize_accepted_entry(paths, sha, current[sha])
            if not matches_rows(conn, artifact, new[sha]):
                bad.add(sha)
    return _replay_classified(paths, baseline, target, prior, current, old, new, bad)


def _check_inputs(target, prior, current, old, new):
    if target.exists() or target.is_symlink():
        raise ValueError("TARGET_EXISTS")
    if old.keys() != prior.keys() or new.keys() != current.keys():
        raise ValueError("ROUTE_MEMBERSHIP_MISMATCH")
    if any(current.get(sha) != entry for sha, entry in prior.items()):
        raise ValueError("NON_APPEND_ONLY")


def planned_hybrid_replay(paths, baseline, target, prior, current, old):
    """Collect conservative eligibility during existing canonical route planning."""
    if target.exists() or target.is_symlink():
        raise ValueError("TARGET_EXISTS")
    families = build_official_families(
        artifact for _, artifact in c._iter_normalized_entries(
            paths, current, adapter="chatgpt-export")
    )
    new = {}
    bad = set()
    with closing(sqlite3.connect(baseline)) as conn:
        for _, artifact in c._iter_normalized_entries(paths, current):
            sha = artifact.artifact_sha256
            route = route_artifact(artifact, families)
            new[sha] = route
            if sha in prior:
                if not plain(artifact) or old.get(sha) != route:
                    bad.add(sha)
            elif not matches_rows(conn, artifact, route):
                bad.add(sha)
    _check_inputs(target, prior, current, old, new)
    # Unsupported old evidence in an unaffected component is not work.
    _, affected = affected_scope(old, new)
    return new, _replay_classified(
        paths, baseline, target, prior, current, old, new, bad & affected)


def _replay_classified(paths, baseline, target, prior, current, old, new, bad):
    additions = current.keys() - prior.keys()
    _, replay = affected_scope(old, new, seeds=bad)
    custody = additions - replay
    intermediate = {sha: entry for sha, entry in current.items()
                    if sha in prior or sha in replay}
    intermediate_routes = {sha: new[sha] for sha in intermediate}
    try:
        result = replay_scope(paths, baseline, target, prior, intermediate, old, intermediate_routes)
        if result["replayed"] != replay:
            raise RuntimeError("REPLAY_CLOSURE_MISMATCH")
        with closing(sqlite3.connect(target)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN")
            # A physical guard for this experiment, not a new runtime policy.
            for operation in ("INSERT", "UPDATE", "DELETE"):
                conn.execute(f"""CREATE TEMP TRIGGER no_message_{operation}
                    BEFORE {operation} ON messages
                    BEGIN SELECT RAISE(ABORT,'CUSTODY_MESSAGE_MUTATION'); END""")
            touched = set()
            sources = 0
            for sha in sorted(custody):
                artifact = c._normalize_accepted_entry(paths, sha, current[sha])
                route = new[sha]
                delta = c.apply_normalized_artifact_to_projection(
                    conn, paths, artifact, str(current[sha]["accepted_at"]), route,
                    finalize_session_state=False)
                if delta["novel_messages"] or delta["reused_messages"] != len(artifact.messages):
                    raise RuntimeError("CUSTODY_MESSAGE_MUTATION")
                sources += delta["provenance_additions"]
                touched.update((route.accepted_session_id, route.projected_session_id))
            for sid in sorted(touched):
                c._recompute_session_metadata(conn, sid)
            c._assert_global_transaction_invariants(conn)
            conn.commit()
        return {"replayed": len(replay), "custody_only": len(custody), "source_links": sources}
    except Exception:
        target.unlink(missing_ok=True)
        raise
