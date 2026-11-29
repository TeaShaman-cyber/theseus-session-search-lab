"""Research-only closure replay on a disposable copy, never a production writer."""
from collections import defaultdict, deque
from contextlib import closing
import sqlite3

from session_search import corpus_store as c


def affected_scope(old, new, *, seeds=None):
    """Least connected closure of changed/new edges in the union route graph."""
    if old.keys() - new.keys():
        raise ValueError("NON_APPEND_ONLY")
    incident = defaultdict(set)
    endpoints = defaultdict(set)
    for routes in (old, new):
        for sha, route in routes.items():
            for sid in (route.accepted_session_id, route.projected_session_id):
                incident[sid].add(sha)
                endpoints[sha].add(sid)
    artifacts = ({sha for sha, route in new.items() if old.get(sha) != route}
                 if seeds is None else set(seeds))
    sessions = set().union(*(endpoints[sha] for sha in artifacts))
    queue = deque(sessions)
    while queue:
        for sha in incident[queue.popleft()] - artifacts:
            artifacts.add(sha)
            for sid in endpoints[sha] - sessions:
                sessions.add(sid)
                queue.append(sid)
    return sessions, artifacts


def replay_scope(paths, baseline, target, prior, current, old, new):
    """Frozen synthetic fixture inputs only. Full route planning is upstream."""
    if target.exists() or target.is_symlink():
        raise ValueError("TARGET_EXISTS")
    if old.keys() != prior.keys() or new.keys() != current.keys():
        raise ValueError("ROUTE_MEMBERSHIP_MISMATCH")
    if any(current.get(sha) != entry for sha, entry in prior.items()):
        raise ValueError("NON_APPEND_ONLY")
    sessions, artifacts = affected_scope(old, new)
    try:
        with closing(sqlite3.connect(baseline)) as src, closing(sqlite3.connect(target)) as conn:
            src.backup(conn)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN")
            conn.execute("CREATE TEMP TABLE affected_sessions(sid TEXT PRIMARY KEY)")
            conn.executemany("INSERT INTO affected_sessions VALUES (?)", [(sid,) for sid in sorted(sessions)])
            conn.execute("CREATE TEMP TABLE affected_artifacts(sha TEXT PRIMARY KEY)")
            conn.executemany("INSERT INTO affected_artifacts VALUES (?)", [(sha,) for sha in sorted(artifacts)])
            # Delete FTS tokens with their original text before deleting messages.
            conn.execute("""
                INSERT INTO messages_fts(messages_fts,rowid,text)
                SELECT 'delete',row_id,text FROM messages
                WHERE session_id IN (SELECT sid FROM affected_sessions)
                AND text<>'' AND search_class<>'hidden'
            """)
            conn.execute("""
                DELETE FROM message_sources
                WHERE message_row_id IN (SELECT row_id FROM messages
                    WHERE session_id IN (SELECT sid FROM affected_sessions))
                OR page_id IN (SELECT p.page_id FROM payload_pages p JOIN artifacts a
                    ON a.artifact_id=p.artifact_id
                    WHERE a.sha256 IN (SELECT sha FROM affected_artifacts))
            """)
            conn.execute("DELETE FROM messages WHERE session_id IN (SELECT sid FROM affected_sessions)")
            conn.execute("DELETE FROM payload_pages WHERE artifact_id IN (SELECT artifact_id FROM artifacts WHERE sha256 IN (SELECT sha FROM affected_artifacts))")
            conn.execute("DELETE FROM artifact_routes WHERE artifact_id IN (SELECT artifact_id FROM artifacts WHERE sha256 IN (SELECT sha FROM affected_artifacts))")
            conn.execute("DELETE FROM artifacts WHERE sha256 IN (SELECT sha FROM affected_artifacts)")
            conn.execute("DELETE FROM sessions WHERE session_id IN (SELECT sid FROM affected_sessions)")
            for sha in sorted(artifacts):
                artifact = c._normalize_accepted_entry(paths, sha, current[sha])
                c.apply_normalized_artifact_to_projection(
                    conn, paths, artifact, str(current[sha]["accepted_at"]), new[sha],
                    finalize_session_state=False,
                )
                c.assert_transaction_invariants(conn, artifact, check_global=False)
            for row in conn.execute("SELECT session_id FROM sessions WHERE session_id IN (SELECT sid FROM affected_sessions) ORDER BY session_id").fetchall():
                c._recompute_ordinals(conn, row[0])
                c._recompute_session_metadata(conn, row[0])
            c._assert_global_transaction_invariants(conn)
            conn.commit()
        return {"sessions": sessions, "replayed": artifacts}
    except Exception:
        target.unlink(missing_ok=True)
        raise
