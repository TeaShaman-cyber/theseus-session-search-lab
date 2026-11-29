"""Research oracle; materializes streams, not a bounded-memory production audit."""
from collections import Counter, defaultdict
from pathlib import Path
import tempfile

from session_search import corpus_store as c


def partition_routes(routes, *, max_artifacts):
    """Pack disjoint route components; a component may exceed the soft cap."""
    if max_artifacts < 1:
        raise ValueError("positive partition size required")
    incident = defaultdict(set)
    for sha, route in routes.items():
        for sid in (route.accepted_session_id, route.projected_session_id):
            incident[sid].add(sha)
    seen = set()
    visited_sessions = set()
    components = []
    for sha in sorted(routes):
        if sha in seen:
            continue
        component = {sha}
        seen.add(sha)
        pending = [sha]
        while pending:
            route = routes[pending.pop()]
            for sid in (route.accepted_session_id, route.projected_session_id):
                if sid in visited_sessions:
                    continue
                visited_sessions.add(sid)
                neighbors = incident[sid] - seen
                seen.update(neighbors)
                component.update(neighbors)
                pending.extend(neighbors)
        components.append(component)
    parts = []
    batch = set()
    # Pack small components together without splitting large ones.
    for component in sorted(components, key=lambda x: (-len(x), min(x))):
        if batch and len(batch) + len(component) > max_artifacts:
            parts.append(batch)
            batch = set()
        batch.update(component)
    if batch:
        parts.append(batch)
    return parts


def compare_parts(paths, *, max_artifacts):
    """Frozen synthetic corpus only: compare exact multiset union of streams.

    Global FTS statistics are not composable by row union. This is deliberately
    not a VERIFIED result and never substitutes for verify_corpus.
    """
    entries = c.read_accepted_ledger(paths)
    current = c._verify_projection(paths, paths.db, ledger_override=entries)
    if current["status"] != "VERIFIED":
        return current
    routes = c._plan_projection_routes_for_entries(paths, entries)
    parts = partition_routes(routes, max_artifacts=max_artifacts) or [set()]
    expected = c.semantic_snapshot(paths.root)
    labels = [label for label, _ in c._SEMANTIC_STREAM_QUERIES
              if label != "fts_config"]
    outstanding = {label: Counter(expected[label]) for label in labels}
    seen_artifacts = set()
    seen_sessions = set()
    fts_rows = 0
    with tempfile.TemporaryDirectory(prefix="ss-partition-reference-") as td:
        for part in parts:
            if part & seen_artifacts:
                raise RuntimeError("PARTITION_ARTIFACT_OVERLAP")
            seen_artifacts.update(part)
            selected = {sha: entries[sha] for sha in part}
            candidate = Path(td) / "part.sqlite3"
            c._populate_projection_from_entries(
                paths, candidate, selected, routes={sha: routes[sha] for sha in part})
            verified = c._verify_projection(paths, candidate, ledger_override=selected)
            if verified["status"] != "VERIFIED":
                return verified
            snapshot = c.semantic_snapshot(paths.root, candidate)
            session_ids = {row[0] for row in snapshot["sessions"]}
            if session_ids & seen_sessions:
                raise RuntimeError("PARTITION_SESSION_OVERLAP")
            seen_sessions.update(session_ids)
            for label in labels:
                outstanding[label].subtract(snapshot[label])
            for label in ("fts_config", "fts_definition"):
                if snapshot[label] != expected[label]:
                    return {"status": "MISMATCH", "component": label}
            fts_rows += snapshot["fts_rows"]
            candidate.unlink()
    if seen_artifacts != entries.keys():
        raise RuntimeError("PARTITION_ARTIFACT_COVERAGE")
    if seen_sessions != {row[0] for row in expected["sessions"]}:
        return {"status": "MISMATCH", "component": "sessions"}
    for label in labels:
        if any(outstanding[label].values()):
            return {"status": "MISMATCH", "component": label}
    if fts_rows != expected["fts_rows"]:
        return {"status": "MISMATCH", "component": "fts_rows"}
    return {"status": "LOCAL_STREAMS_EQUAL_GLOBAL_STATS_UNCHECKED",
            "parts": len(parts), "artifacts": len(entries)}
