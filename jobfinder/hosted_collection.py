"""Request-bound collection of a small set of official public employer boards.

The caller must await ``run`` (or run it in an awaited threadpool). No work is
detached from the request. Jobs use the same identity, scoring and eligibility
pipeline as the CLI; failed boards never delete or close previously saved jobs.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import time
import uuid

import httpx
import requests

from . import config, store, workbench
from .discover import ats_boards


@dataclass(frozen=True)
class Board:
    kind: str
    token: str
    company: str

    @property
    def source(self):
        return f"{self.kind}:{self.token}"

    @property
    def url(self):
        if self.kind == "greenhouse":
            return ats_boards.GREENHOUSE_URL.format(token=self.token) + "?content=true"
        return ats_boards.ASHBY_URL.format(token=self.token)


# Explicit employer boards, not historical job counts or fictional seed rows.
# A request can select a subset but cannot introduce an arbitrary URL or token.
BOARDS = (
    Board("greenhouse", "hackerrank", "HackerRank"),
    Board("greenhouse", "observeai", "Observe.AI"),
    Board("ashby", "g2", "G2"),
)
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_ROWS_PER_BOARD = 100
NETWORK_BUDGET_SECONDS = 35
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 6
RUN_BUDGET_SECONDS = 210
LEASE_SECONDS = 240
_LEASE_NAME = "public-boards"


class CollectionLimit(RuntimeError):
    """An explicit response or request budget was exceeded."""


class LeaseLost(RuntimeError):
    """An expired request must not overwrite a subsequent collection."""


def _stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def _prepare(conn):
    workbench.prepare(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS hosted_scan_lease(
        name TEXT PRIMARY KEY, token TEXT NOT NULL, expires_at REAL NOT NULL,
        run_id INTEGER NOT NULL REFERENCES workbench_runs(id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS hosted_scan_sources(
        run_id INTEGER NOT NULL REFERENCES workbench_runs(id), source TEXT NOT NULL,
        state TEXT NOT NULL, received INTEGER NOT NULL DEFAULT 0,
        error TEXT NOT NULL DEFAULT '', PRIMARY KEY(run_id, source))""")


def _reserve(clock):
    token = uuid.uuid4().hex
    with store.session() as conn:
        _prepare(conn)
        conn.execute("BEGIN IMMEDIATE")
        now = clock()
        prior = conn.execute("SELECT * FROM hosted_scan_lease WHERE name=?",
                             (_LEASE_NAME,)).fetchone()
        if prior and prior["expires_at"] > now:
            return None, prior["run_id"]
        if prior:
            # A platform timeout can prevent finally from running. The next
            # claim makes that interrupted receipt explicit before takeover.
            conn.execute("""UPDATE workbench_runs SET finished=?,scan_state='interrupted'
                WHERE id=? AND finished IS NULL""", (_stamp(now), prior["run_id"]))
        run_id = conn.execute(
            "INSERT INTO workbench_runs(started,scan_state) VALUES(?,'running')",
            (_stamp(now),),
        ).lastrowid
        conn.execute("""INSERT INTO hosted_scan_lease VALUES(?,?,?,?)
            ON CONFLICT(name) DO UPDATE SET token=excluded.token,
            expires_at=excluded.expires_at,run_id=excluded.run_id""",
            (_LEASE_NAME, token, now + LEASE_SECONDS, run_id))
        return token, run_id


def _guard(conn, token, clock):
    row = conn.execute("SELECT token,expires_at FROM hosted_scan_lease WHERE name=?",
                       (_LEASE_NAME,)).fetchone()
    if row is None or row["token"] != token or row["expires_at"] <= clock():
        raise LeaseLost("Collection reservation expired")


def _selected_boards(board_scope):
    if board_scope is None:
        return BOARDS
    if isinstance(board_scope, str):
        raise ValueError("board_scope must be a sequence of approved board names")
    names = tuple(dict.fromkeys(board_scope))
    approved = {board.source: board for board in BOARDS}
    if not names or any(name not in approved for name in names):
        raise ValueError("Choose an approved public employer board")
    return tuple(approved[name] for name in names)


def _bounded_json(url, *, deadline, monotonic):
    if url not in {board.url for board in BOARDS}:
        raise ValueError("Unapproved public employer endpoint")
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise CollectionLimit("network budget exhausted")
    timeout = httpx.Timeout(min(READ_TIMEOUT_SECONDS, remaining),
                            connect=min(CONNECT_TIMEOUT_SECONDS, remaining))

    async def read():
        # The outer deadline cancels even a response that trickles bytes without
        # ever exceeding a socket read timeout. Nothing outlives this request.
        async with asyncio.timeout(remaining):
            async with httpx.AsyncClient(
                headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
                timeout=timeout, follow_redirects=False,
            ) as client:
                async with client.stream("GET", url) as response:
                    response.raise_for_status()
                    if response.status_code != 200:
                        raise ats_boards.BoardError("Public board did not return HTTP 200")
                    length = response.headers.get("Content-Length", "")
                    if length.isdigit() and int(length) > MAX_RESPONSE_BYTES:
                        raise CollectionLimit("response size limit exceeded")
                    payload = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        if monotonic() >= deadline:
                            raise CollectionLimit("network budget exhausted")
                        if len(payload) + len(chunk) > MAX_RESPONSE_BYTES:
                            raise CollectionLimit("response size limit exceeded")
                        payload.extend(chunk)
                    return json.loads(payload)

    try:
        return asyncio.run(read())
    except TimeoutError as exc:
        raise CollectionLimit("network budget exhausted") from exc


def _error(exc):
    # Store useful, bounded receipts without persisting response bodies,
    # connection URLs, headers or provider credentials in an exception string.
    if isinstance(exc, CollectionLimit):
        return str(exc)
    if isinstance(exc, (requests.Timeout, httpx.TimeoutException)):
        return "Public board request timed out"
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"Public board returned HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"Public board returned HTTP {exc.response.status_code}"
    if isinstance(exc, (ValueError, TypeError, KeyError, ats_boards.BoardError)):
        return "Invalid public board response"
    return type(exc).__name__


def _sources(boards, *, deadline, monotonic, fetch_json):
    postings, receipts = [], []
    for board in boards:
        try:
            if monotonic() >= deadline:
                raise CollectionLimit("network budget exhausted")

            def get_json(url):
                if url != board.url:
                    raise ValueError("Unapproved public employer endpoint")
                payload = (fetch_json(url) if fetch_json is not None else
                           _bounded_json(url, deadline=deadline, monotonic=monotonic))
                rows = ats_boards._jobs(payload, board.kind, "jobs")
                if len(rows) > MAX_ROWS_PER_BOARD:
                    raise CollectionLimit("board row limit exceeded")
                return payload

            kwargs = {"company": board.company, "get_json": get_json}
            if board.kind == "greenhouse":
                kwargs["with_content"] = True
            found = ats_boards.adapter(board.kind)(board.token, **kwargs)
            if any(not p.board_posting_id or not p.url or not p.title for p in found):
                raise ats_boards.BoardError("Public board has incomplete job identities")
            postings.extend(found)
            receipts.append({"source": board.source, "state": "ok",
                             "received": len(found), "error": ""})
        except Exception as exc:  # Every board has an independent durable outcome.
            receipts.append({"source": board.source, "state": "failed",
                             "received": 0, "error": _error(exc)})
    return postings, receipts


def _notes(receipts):
    return [(f"{r['source']}: {r['received']} posting(s)" if r["state"] == "ok" else
             f"{r['source']} failed: {r['error']}") for r in receipts]


def status(run_id=None, *, clock=None):
    """Read a durable receipt, including board failures, across function instances."""
    with store.session() as conn:
        _prepare(conn)
        if run_id is None:
            row = conn.execute("""SELECT * FROM workbench_runs WHERE id IN
                (SELECT run_id FROM hosted_scan_sources UNION SELECT run_id FROM hosted_scan_lease)
                ORDER BY id DESC LIMIT 1""").fetchone()
        else:
            row = conn.execute("SELECT * FROM workbench_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return {"state": "idle", "run_id": None, "sources": []}
        sources = [dict(source) for source in conn.execute(
            "SELECT source,state,received,error FROM hosted_scan_sources WHERE run_id=? ORDER BY source",
            (row["id"],)).fetchall()]
        state = row["scan_state"]
        if state == "running":
            lease = conn.execute("SELECT expires_at FROM hosted_scan_lease WHERE run_id=?",
                                 (row["id"],)).fetchone()
            if not lease or lease["expires_at"] <= (clock or time.time)():
                state = "interrupted"
        return {"state": state, "run_id": row["id"], "started": row["started"],
                "finished": row["finished"], "received": row["received"],
                "found": sum(source["received"] for source in sources),
                "unique": row["received"], "new": row["new_count"], "successful": row["successful"],
                "failures": row["failures"], "sources": sources, "notes": _notes(sources)}


def run(profile, *, board_scope=None, fetch_json=None, clock=None, monotonic=None):
    """Collect approved boards synchronously; safe to await from a hosted route.

    ``board_scope`` contains e.g. ``greenhouse:hackerrank`` and defaults to all
    three boards. Transport and clocks are injectable for deterministic offline
    tests. This entrypoint never enables an LLM, secondary JD fetches or email.
    """
    from jf import _sweep

    boards = _selected_boards(board_scope)
    clock = clock or time.time
    monotonic = monotonic or time.monotonic
    token, run_id = _reserve(clock)
    if token is None:
        return {**status(run_id, clock=clock), "state": "busy"}
    deadline = monotonic() + RUN_BUDGET_SECONDS
    receipts = []
    result = None
    state = "failed"
    error = ""

    def write_guard(conn):
        _guard(conn, token, clock)
        if monotonic() >= deadline:
            raise CollectionLimit("collection time budget exhausted")

    def source_runner(_profile, _config):
        nonlocal receipts
        postings, receipts = _sources(
            boards, deadline=monotonic() + NETWORK_BUDGET_SECONDS,
            monotonic=monotonic, fetch_json=fetch_json)
        with store.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            write_guard(conn)
            conn.executemany("INSERT INTO hosted_scan_sources VALUES(?,?,?,?,?)",
                             ((run_id, r["source"], r["state"], r["received"], r["error"])
                              for r in receipts))
        return postings, _notes(receipts)

    try:
        result = _sweep(profile, classify=False, fetch_jds=False, verbose=False,
                        source_runner=source_runner,
                        write_guard=write_guard, write_batch_size=2)
        state, _, _ = workbench.source_coverage(result)
    except LeaseLost:
        state = "interrupted"
        error = "Collection reservation expired; a later request can retry"
    except Exception as exc:
        error = _error(exc)
    finally:
        with store.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # Token fencing also applies to completion: an old request can
            # never finish a new owner's receipt or release its reservation.
            owner = conn.execute("SELECT token FROM hosted_scan_lease WHERE name=?",
                                 (_LEASE_NAME,)).fetchone()
            if owner is not None and owner["token"] == token:
                conn.execute("""UPDATE workbench_runs SET finished=?,scan_state=?,received=?,
                    new_count=?,successful=?,failures=? WHERE id=?""",
                    (_stamp(clock()), state, len(result.postings) if result else 0,
                     result.new_count if result else 0,
                     sum(r["state"] == "ok" for r in receipts),
                     sum(r["state"] == "failed" for r in receipts), run_id))
                conn.execute("DELETE FROM hosted_scan_lease WHERE name=? AND token=?",
                             (_LEASE_NAME, token))
    output = status(run_id, clock=clock)
    if error:
        output["error"] = error
    return output


def run_scan(profile=None, **kwargs):
    """Dashboard/cron interface: a finished task plus the actual scan state."""
    if profile is None:
        from .profile import load_profile
        profile = load_profile()
    result = run(profile, **kwargs)
    return {**result, "scan_state": result["state"],
            "state": "done" if result["state"] in ("ok", "partial") else "error"}
