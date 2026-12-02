"""Verify SQLite actions on a dedicated test connection, not a live service."""
from contextlib import closing
from pathlib import Path
import sqlite3


def assert_sqlite_readonly(database, operation):
    """Run operation(connection) on an existing disposable database without SQL writes.

    The authorizer checks this connection only. It rejects PRAGMAs conservatively,
    including read-only ones; it cannot observe other connections or side effects
    of user-defined functions. The fresh connection must not escape the callback.
    """
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
               sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT}
    if hasattr(sqlite3, 'SQLITE_RECURSIVE'):
        allowed.add(sqlite3.SQLITE_RECURSIVE)
    denied = []

    def authorizer(action, arg1, arg2, database_name, trigger):
        if action not in allowed:
            denied.append(action)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    uri = Path(database).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.set_authorizer(authorizer)
        try:
            value = operation(connection)
        except Exception as exc:
            if denied:
                raise AssertionError('SQLite read-only operation attempted a forbidden SQL action') from exc
            raise
        if denied:
            raise AssertionError('SQLite read-only operation attempted a forbidden SQL action')
        return value
