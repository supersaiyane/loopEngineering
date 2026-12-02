import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scripts.sqlite_readonly import assert_sqlite_readonly


class SQLiteReadonlyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'test.db'
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('CREATE TABLE tasks (id INTEGER PRIMARY KEY, status TEXT NOT NULL)')
            conn.execute("INSERT INTO tasks(status) VALUES ('todo')")

    def test_read_operation_returns_its_result(self):
        result = assert_sqlite_readonly(self.db, lambda conn: conn.execute('SELECT status FROM tasks').fetchone())
        self.assertEqual(result, ('todo',))

    def test_noop_update_is_detected_even_if_the_operation_swallows_the_error(self):
        def operation(conn):
            try:
                conn.execute('UPDATE tasks SET status = status')
            except sqlite3.DatabaseError:
                pass
            return conn.execute('SELECT status FROM tasks').fetchone()
        with self.assertRaisesRegex(AssertionError, 'read.only'):
            assert_sqlite_readonly(self.db, operation)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('SELECT status FROM tasks').fetchone(), ('todo',))

    def test_pragma_write_is_detected(self):
        with self.assertRaisesRegex(AssertionError, 'read.only'):
            assert_sqlite_readonly(self.db, lambda conn: conn.execute('PRAGMA user_version = 7'))
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 0)

    def test_missing_database_is_not_created(self):
        missing = Path(self.tmp.name) / 'missing.db'
        with self.assertRaises(sqlite3.OperationalError):
            assert_sqlite_readonly(missing, lambda conn: None)
        self.assertFalse(missing.exists())

    def test_database_names_with_uri_characters_are_opened_correctly(self):
        named = Path(self.tmp.name) / 'sample ?# file.db'
        with closing(sqlite3.connect(named)) as conn, conn:
            conn.execute('CREATE TABLE item (value INTEGER)')
            conn.execute('INSERT INTO item VALUES (2)')
        result = assert_sqlite_readonly(named, lambda conn: conn.execute('SELECT max(value) FROM item').fetchone())
        self.assertEqual(result, (2,))

    def test_unrelated_application_error_is_not_reported_as_a_write(self):
        def operation(conn):
            raise ValueError('application error')
        with self.assertRaisesRegex(ValueError, 'application error'):
            assert_sqlite_readonly(self.db, operation)


if __name__ == '__main__':
    unittest.main()
