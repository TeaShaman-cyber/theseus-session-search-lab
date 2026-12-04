"""Synthetic reference only: compare a verified bundle with committed PG rows.

Run inside the existing disposable PostgreSQL QA harness, never against Neon.
Does not mark a generation READY or alter any production authority.
"""

import csv
import io
import json
import re
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

from session_search import shard_bundle as bundle
from session_search.corpus_store import ingest_artifact
from session_search.neon_materializer import _projection_source_digest
from tests.test_corpus_store import _message, _write_capture

NULL_MARKER = "__SESSION_QA_NULL__"


def _copy_rows(table, columns, rows):
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    for row in rows:
        assert NULL_MARKER not in row
        writer.writerow([NULL_MARKER if value is None else value for value in row])
    return (
        f"COPY session_search.{table} ({columns}) FROM STDIN "
        f"WITH (FORMAT csv, NULL '{NULL_MARKER}');\n" + output.getvalue() + "\\.\n"
    )


def _fixture(root):
    corpus = root / "corpus"
    for index, sid in enumerate(("A", "a", "e\u0301", "é", "я")):
        capture = _write_capture(
            root / f"{index}.zip",
            sid,
            [
                _message(
                    "first",
                    'Unicode café, "茶"\nsecond line',
                    1700000000.1234567,
                    role="user",
                ),
                _message("second", "same text", None),
            ],
            title="Synthetic " + sid,
        )
        assert ingest_artifact(capture, corpus)["status"] == "INGESTED"
    path = root / "bundle.zip"
    receipt = bundle.build_bundle(
        corpus,
        provider="chatgpt",
        shard_id="chatgpt-0001",
        output_path=path,
    )
    assert bundle.verify_bundle(path) == receipt
    with ZipFile(path) as archive:
        manifest = bundle._read_manifest(archive)
        sessions = bundle._typed_sessions(
            bundle._csv_rows(archive, "sessions.csv", bundle.SESSION_COLUMNS)
        )
        messages = bundle._typed_messages(
            bundle._csv_rows(archive, "messages.csv", bundle.MESSAGE_COLUMNS)
        )
    assert len(sessions) == 5
    assert len(messages) == 10
    assert any(row[5] is None for row in messages)
    assert len({(row[0], row[1]) for row in messages}) == len(messages)
    return manifest, sessions, messages


def _load_sql(manifest, sessions, messages):
    generation = manifest["generation_id"]
    assert re.fullmatch(r"[0-9a-f]{64}", generation)
    script = f"\\set generation {generation}\nBEGIN;\nSET LOCAL ROLE session_search_building_loader;\n"
    script += _copy_rows(
        "generations",
        "generation_id,shard_id,provider,source_manifest_sha256,projection_schema_version",
        [
            (
                generation,
                manifest["shard_id"],
                manifest["provider"],
                manifest["source_manifest_sha256"],
                manifest["projection_schema_version"],
            )
        ],
    )
    script += _copy_rows(
        "sessions",
        "generation_id,session_id,title,coverage_state,time_min,time_max",
        [(generation, *row) for row in reversed(sessions)],
    )
    script += _copy_rows(
        "messages",
        "generation_id,session_id,ordinal,message_id,role,search_class,create_time,text",
        [(generation, *row) for row in reversed(messages)],
    )
    # Commit the load before the independent read-only snapshot.
    return (
        script
        + "COMMIT;\n"
        + """
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL ROLE session_search_building_loader;
SET LOCAL extra_float_digits=3;
SELECT json_build_array('generation', generation_id, shard_id, provider,
    source_manifest_sha256, projection_schema_version, state)
FROM session_search.generations WHERE generation_id=:'generation';
SELECT json_build_array('session', session_id, title, coverage_state,
    time_min::text, time_max::text)
FROM session_search.sessions WHERE generation_id=:'generation'
ORDER BY session_id COLLATE "C";
SELECT json_build_array('message', session_id, ordinal, message_id, role,
    search_class, create_time::text, text)
FROM session_search.messages WHERE generation_id=:'generation'
ORDER BY session_id COLLATE "C", ordinal, message_id COLLATE "C";
COMMIT;
"""
    )


def _parse_readback(lines):
    rows = [json.loads(line) for line in lines if line.strip()]
    metadata = [tuple(row[1:]) for row in rows if row[0] == "generation"]
    sessions = [
        (*row[1:4], *(None if value is None else float(value) for value in row[4:6]))
        for row in rows
        if row[0] == "session"
    ]
    messages = [
        (*row[1:6], None if row[6] is None else float(row[6]), row[7])
        for row in rows
        if row[0] == "message"
    ]
    assert len(rows) == len(metadata) + len(sessions) + len(messages)
    return metadata, sessions, messages


def _verify(manifest, sessions, messages, lines):
    generation = manifest["generation_id"]
    metadata, observed_sessions, observed_messages = _parse_readback(lines)
    assert metadata == [
        (
            generation,
            manifest["shard_id"],
            manifest["provider"],
            manifest["source_manifest_sha256"],
            manifest["projection_schema_version"],
            "BUILDING",
        )
    ]
    assert observed_sessions == sessions
    assert observed_messages == messages
    expected = manifest["source_projection_sha256"]
    assert _projection_source_digest(observed_sessions, observed_messages) == expected

    # Negative controls are purely in-memory, not target mutations.
    assert (
        _projection_source_digest(observed_sessions, list(reversed(observed_messages)))
        != expected
    )
    changed = list(observed_messages)
    changed[0] = (*changed[0][:-1], "different synthetic text")
    assert len(changed) == len(observed_messages)
    assert _projection_source_digest(observed_sessions, changed) != expected
    print(
        json.dumps(
            {
                "status": "SYNTHETIC_PROJECTION_MATCH",
                "target_state": "BUILDING",
                "session_count": len(observed_sessions),
                "message_count": len(observed_messages),
                "source_projection_sha256": expected,
                "projection_digest_equal": True,
                "negative_controls": 2,
                "scope": "disposable_postgresql_reference",
            },
            sort_keys=True,
        )
    )


def main():
    # The enclosing shell harness owns all execution and temporary paths.
    # This module is data-only: no database client or process invocation.
    args = sys.argv[1:]
    if args == ["prepare"]:
        with tempfile.TemporaryDirectory() as td:
            print(json.dumps(_fixture(Path(td))))
        return
    if args not in (["sql"], ["verify"]):
        raise SystemExit("EXPECTED_PREPARE_SQL_OR_VERIFY")
    manifest, sessions, messages = json.loads(sys.stdin.readline())
    sessions = [tuple(row) for row in sessions]
    messages = [tuple(row) for row in messages]
    if args == ["sql"]:
        print(_load_sql(manifest, sessions, messages))
        return
    _verify(manifest, sessions, messages, sys.stdin)


if __name__ == "__main__":
    main()
