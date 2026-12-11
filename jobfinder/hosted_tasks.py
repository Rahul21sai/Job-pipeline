"""Small durable receipts for work awaited by a hosted HTTP invocation.

No task outlives its request intentionally. A killed invocation becomes an
interrupted receipt; it is never reported as completed or retried automatically.
"""
from __future__ import annotations

import json
import secrets
import time
from contextlib import contextmanager
from contextvars import ContextVar

from . import store

_OWNER: ContextVar[str | None] = ContextVar("roletrail_task_owner", default=None)
_LEASE_SECONDS = 600  # Longer than the Vercel Hobby invocation ceiling.
_SCHEMA = """CREATE TABLE IF NOT EXISTS hosted_tasks (
    name TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    expires_at REAL NOT NULL,
    payload TEXT NOT NULL
)"""


def claim(name: str, **fields) -> str | None:
    owner = secrets.token_urlsafe(24)
    now = time.time()
    with store.session() as conn:
        conn.execute(_SCHEMA)
        result = conn.execute("""INSERT INTO hosted_tasks(name, owner, expires_at, payload)
            VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET
            owner=excluded.owner, expires_at=excluded.expires_at, payload=excluded.payload
            WHERE hosted_tasks.expires_at <= ?""",
            (name, owner, now + _LEASE_SECONDS,
             json.dumps({**fields, "state": "running"}), now))
        return owner if result.rowcount == 1 else None


@contextmanager
def owner_scope(owner: str):
    token = _OWNER.set(owner)
    try:
        yield
    finally:
        _OWNER.reset(token)


def update(name: str, **fields) -> None:
    owner = _OWNER.get()
    if not owner:
        raise RuntimeError("Hosted task updates require their ownership token.")
    with store.session() as conn:
        conn.execute(_SCHEMA)
        row = conn.execute("SELECT payload FROM hosted_tasks WHERE name=? AND owner=?",
                           (name, owner)).fetchone()
        if row is None:
            return
        payload = {**json.loads(row[0]), **fields}
        if payload.get("state") == "running":
            conn.execute("UPDATE hosted_tasks SET payload=? WHERE name=? AND owner=?",
                         (json.dumps(payload), name, owner))
        else:
            conn.execute("UPDATE hosted_tasks SET payload=?, expires_at=0 WHERE name=? AND owner=?",
                         (json.dumps(payload), name, owner))


def read(name: str) -> dict:
    with store.session() as conn:
        conn.execute(_SCHEMA)
        row = conn.execute("SELECT payload, expires_at FROM hosted_tasks WHERE name=?",
                           (name,)).fetchone()
    if row is None:
        return {"state": "idle"}
    payload = json.loads(row[0])
    if payload.get("state") == "running" and row[1] <= time.time():
        return {**payload, "state": "error",
                "error": "This run was interrupted. Review its receipts before starting again."}
    return payload
