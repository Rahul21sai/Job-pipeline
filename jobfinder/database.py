"""SQLite locally, a shared libSQL primary in the explicitly hosted deployment.

No hosted operation opens a local database as a fallback. Sidecar tables have
fixed namespaces so the owner needs only one remote database. This is a small
DB-API compatibility boundary, not a SQL dialect translation layer.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import importlib
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4


_NAMESPACES = {
    "main": (),
    "vault": ("identity_key", "accounts", "probes", "checks"),
    "watch": ("priority_boards", "priority_limits", "priority_posts"),
}
# Keep strings and comments untouched when namespacing the fixed sidecar SQL.
_SQL_TOKEN = re.compile(
    r"'(?:''|[^'])*'|--[^\n]*(?:\n|$)|/\*[\s\S]*?\*/|"
    r'"(?:""|[^"])*"|`(?:``|[^`])*`|\[[^]]*\]|[A-Za-z_][A-Za-z_0-9]*'
)
_PARAM_TOKEN = re.compile(_SQL_TOKEN.pattern + r"|\?")


def hosted():
    return os.environ.get("JF_HOSTED", "").strip().lower() in {"1", "true", "yes"}


def _settings():
    url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    if not url.startswith(("libsql://", "https://")) or not token:
        raise sqlite3.OperationalError(
            "Hosted storage requires TURSO_DATABASE_URL and TURSO_AUTH_TOKEN."
        )
    return url, token


def _check_path(path, namespace):
    if namespace not in _NAMESPACES:
        raise ValueError("Unknown database namespace.")
    if namespace == "main":
        from . import config
        if Path(path).resolve() != config.DB_PATH.resolve():
            raise sqlite3.OperationalError("Hosted access requires the configured owner database.")


def prepare_parent(path):
    if not hosted():
        Path(path).parent.mkdir(parents=True, exist_ok=True)


def exists(path):
    if hosted():
        _check_path(path, "main")
        _settings()  # Missing credentials must never look like an empty workspace.
        return True
    return Path(path).is_file()


def table_name(name, namespace="main"):
    if hosted() and name in _NAMESPACES[namespace]:
        return f"jf_{namespace}_{name}"
    return name


def _rewrite(sql, namespace):
    names = {name: f"jf_{namespace}_{name}" for name in _NAMESPACES[namespace]}

    def replace(match):
        token = match.group()
        quoted = token[:1] in ('"', '`', '[')
        name = token[1:-1] if quoted else token
        replacement = names.get(name.lower())
        return (token[0] + replacement + token[-1] if quoted else replacement) if replacement else token

    return _SQL_TOKEN.sub(replace, sql) if names else sql


def _call(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except sqlite3.Error:
        raise
    except (ValueError, RuntimeError) as exc:
        # libsql 0.1.11 raises ValueError for SQL/transport errors. Do not expose
        # driver URLs, bound data or credentials in API errors or worker logs.
        message = str(exc).lower()
        if any(word in message for word in ("constraint", "unique", "not null", "foreign key")):
            raise sqlite3.IntegrityError("Remote database constraint failed.") from None
        if "locked" in message or "busy" in message:
            raise sqlite3.OperationalError("Remote database is busy.") from None
        raise sqlite3.OperationalError("Remote database operation failed.") from None


def _parameters(sql, values):
    if isinstance(values, dict):
        raise sqlite3.ProgrammingError("Use positional SQL parameters.")
    values = list(values)
    index = 0

    def replace(match):
        nonlocal index
        if match.group() != "?":
            return match.group()
        current = index
        index += 1
        if current >= len(values):
            return "?"
        value = values[current]
        # libsql 0.1.11 converts Python integers beyond i32 to floats. Binding
        # their decimal text with a SQL cast preserves SQLite's full int64 range.
        if isinstance(value, int) and not -(2 ** 31) <= value < 2 ** 31:
            if not -(2 ** 63) <= value < 2 ** 63:
                raise OverflowError("Python int too large to convert to SQLite INTEGER")
            values[current] = str(value)
            return "CAST(? AS INTEGER)"
        if isinstance(value, (memoryview, bytearray)):
            values[current] = bytes(value)
        return "?"

    return _PARAM_TOKEN.sub(replace, sql), tuple(values)


class Row:
    """The sqlite3.Row operations used by the app, including tuple iteration."""

    def __init__(self, description, values):
        self._values = tuple(values)
        self._names = tuple(column[0] for column in description)
        self._indices = {}
        for index, name in enumerate(self._names):
            self._indices.setdefault(name.casefold(), index)

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                key = self._indices[key.casefold()]
            except KeyError:
                raise IndexError("No item with that key") from None
        return self._values[key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return list(self._names)


class Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.arraysize = 1
        self.row_factory = connection.row_factory
        self.description = None
        self.lastrowid = None
        self.rowcount = -1
        self._cursor = None
        self._done = False
        self._closed = False

    def _check(self):
        if self._closed or self.connection._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database cursor.")

    def execute(self, sql, parameters=()):
        self._check()
        self.connection._check_read(sql)
        sql = _rewrite(sql, self.connection.namespace)
        sql, parameters = _parameters(sql, parameters)
        self._cursor = _call(self.connection._raw.execute, sql, parameters)
        self.description = self._cursor.description
        self.lastrowid = self._cursor.lastrowid
        self.rowcount = self._cursor.rowcount if not self.description else -1
        self._done = False
        return self

    def executemany(self, sql, parameters):
        count = 0
        for values in parameters:
            self.execute(sql, values)
            count += max(0, self.rowcount)
        self.rowcount = count
        self.lastrowid = None
        return self

    def executescript(self, sql):
        self._check()
        if self.connection.read_only:
            raise sqlite3.OperationalError("Cannot write through a read-only database connection.")
        # Match sqlite3's legacy executescript transaction boundary. The native
        # Connection method silently drops errors; only Cursor propagates them.
        self.connection.commit()
        self._cursor = _call(self.connection._raw.cursor)
        _call(self._cursor.executescript, _rewrite(sql, self.connection.namespace))
        self.description, self.rowcount, self.lastrowid = None, -1, None
        self._done = True
        return self

    def _row(self, values):
        if self.row_factory is sqlite3.Row:
            return Row(self.description, values)
        return self.row_factory(self, values) if self.row_factory else tuple(values)

    def fetchone(self):
        self._check()
        if self._done or self._cursor is None or not self.description:
            return None
        values = _call(self._cursor.fetchone)
        if values is None:
            self._done = True
            return None
        return self._row(values)

    def fetchmany(self, size=None):
        size = self.arraysize if size is None else size
        if size < 0:
            return self.fetchall()
        result = []
        for _ in range(size):
            row = self.fetchone()
            if row is None:
                break
            result.append(row)
        return result

    def fetchall(self):
        return list(self)

    def __iter__(self):
        return self

    def __next__(self):
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row

    def close(self):
        if self._cursor is not None and not self._closed:
            _call(self._cursor.close)
        self._closed = True


class Connection:
    def __init__(self, raw, *, namespace="main", read_only=False):
        self._raw = raw
        self.namespace = namespace
        self.read_only = read_only
        self.row_factory = None
        self._closed = False

    def _check_read(self, sql):
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        if self.read_only:
            # All read-only call sites use these fixed query forms. Reject other
            # forms instead of pretending URI mode=ro applies to remote HTTP.
            clean = re.sub(r"(?s)/\*.*?\*/|--[^\n]*", "", sql).strip()
            if not re.match(r"(?is)^(SELECT\b|BEGIN\s*;?\s*$|COMMIT\b|ROLLBACK\b|"
                            r"PRAGMA\s+(?:table_info\s*\(|foreign_keys\s*(?:=\s*ON)?\s*;?\s*$))", clean):
                raise sqlite3.OperationalError("Cannot write through a read-only database connection.")

    def cursor(self):
        self._check_read("SELECT 1")
        return Cursor(self)

    def execute(self, sql, parameters=()):
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, parameters):
        return self.cursor().executemany(sql, parameters)

    def executescript(self, sql):
        return self.cursor().executescript(sql)

    @property
    def in_transaction(self):
        return self._raw.in_transaction

    def commit(self):
        self._check_read("COMMIT")
        return _call(self._raw.commit)

    def rollback(self):
        self._check_read("ROLLBACK")
        return _call(self._raw.rollback)

    def close(self):
        if not self._closed:
            try:
                self.rollback()
            finally:
                _call(self._raw.close)
                self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        self.rollback() if kind else self.commit()
        return False


def connect(path, *, read_only=False, must_exist=False, timeout=5, namespace="main"):
    if not hosted():
        if read_only or must_exist:
            uri = Path(path).resolve().as_uri() + ("?mode=ro" if read_only else "?mode=rw")
            return sqlite3.connect(uri, uri=True, timeout=timeout)
        return sqlite3.connect(str(path), timeout=timeout)
    _check_path(path, namespace)
    url, token = _settings()
    try:
        driver = importlib.import_module("libsql")
    except ImportError:
        raise sqlite3.OperationalError("Hosted storage requires the libsql package.") from None
    raw = _call(driver.connect, database=url, auth_token=token, timeout=timeout)
    return Connection(raw, namespace=namespace, read_only=read_only)


@contextmanager
def operation_lock(name):
    """Exclude workers across external I/O without holding a SQL transaction.

    A killed operation leaves its ownership row for explicit recovery. Never
    steal a timed-out lock: the former worker may still be sending a request.
    """
    from . import config
    owner = uuid4().hex
    with closing(connect(config.DB_PATH)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS jf_operation_locks(
            name TEXT PRIMARY KEY, owner TEXT NOT NULL, acquired_at INTEGER NOT NULL)""")
        db.commit()
        try:
            db.execute("INSERT INTO jf_operation_locks VALUES (?,?,?)", (name, owner, int(time.time())))
            db.commit()
        except sqlite3.IntegrityError:
            raise sqlite3.OperationalError(
                "Another operation owns this lock; an interrupted operation needs verified recovery."
            ) from None
    try:
        yield owner
    finally:
        release_operation_lock(name, owner)


def release_operation_lock(name, owner):
    """Release only the inspected owner token, after confirming it has stopped."""
    from . import config
    with closing(connect(config.DB_PATH)) as db:
        changed = db.execute("DELETE FROM jf_operation_locks WHERE name=? AND owner=?", (name, owner)).rowcount
        db.commit()
        return bool(changed)
