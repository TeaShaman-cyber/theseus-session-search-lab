"""Shared contract for SQLite insert identities."""

import sqlite3


def inserted_rowid(cursor: sqlite3.Cursor) -> int:
    rowid = cursor.lastrowid
    if rowid is None:
        raise TypeError("SQLite INSERT returned no row id")
    return int(rowid)
