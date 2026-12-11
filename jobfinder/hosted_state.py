"""Small private owner settings in the application database, never a worker file."""

from __future__ import annotations

import json
from contextlib import closing

from . import config, database, store

_TABLE = """CREATE TABLE IF NOT EXISTS hosted_owner_state (
    name TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL
)"""
_MAX_BYTES = 256 * 1024


def read(name: str, default=None):
    with closing(database.connect(config.DB_PATH, read_only=True, must_exist=True)) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hosted_owner_state'").fetchone() is None:
            return default
        row = conn.execute("SELECT payload FROM hosted_owner_state WHERE name=?", (name,)).fetchone()
    return default if row is None else json.loads(row[0])


def write(name: str, value, *, merge: bool = False) -> None:
    """A merge reads and updates under one writer transaction across instances."""
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(_TABLE)
        if merge:
            row = conn.execute("SELECT payload FROM hosted_owner_state WHERE name=?", (name,)).fetchone()
            current = json.loads(row[0]) if row else {}
            if not isinstance(current, dict) or not isinstance(value, dict):
                raise ValueError("Only object settings can be merged.")
            value = current | value
        payload = json.dumps(value, ensure_ascii=False)
        if len(payload.encode("utf-8")) > _MAX_BYTES:
            raise ValueError("This setting exceeds the saved data limit.")
        conn.execute("""INSERT INTO hosted_owner_state(name,payload,updated_at) VALUES(?,?,?)
                        ON CONFLICT(name) DO UPDATE SET payload=excluded.payload,
                                                       updated_at=excluded.updated_at""",
                     (name, payload, store.now()))
