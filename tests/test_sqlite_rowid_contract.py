import sqlite3
import unittest
from contextlib import closing

from session_search.sqlite_contract import inserted_rowid


class SQLiteRowIdContractTest(unittest.TestCase):
    def test_insert_preserves_actual_row_identity(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE TABLE example (id INTEGER PRIMARY KEY)")
            for rowid in (-1, 0, 42):
                with self.subTest(rowid=rowid):
                    cursor = conn.execute("INSERT INTO example VALUES (?)", (rowid,))
                    self.assertEqual(inserted_rowid(cursor), rowid)

    def test_missing_insert_identity_fails_without_fabricating_id(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            cursor = conn.cursor()
            self.assertIsNone(cursor.lastrowid)
            with self.assertRaisesRegex(TypeError, "SQLite INSERT returned no row id"):
                inserted_rowid(cursor)
