"""Review selected links locally. Only an explicit provider preview can use the network."""

from __future__ import annotations

import base64
from collections import OrderedDict
from dataclasses import asdict, dataclass
from email.errors import MessageError
from ipaddress import ip_address
import hashlib
import json
import re
from secrets import token_urlsafe
import sqlite3
from threading import Lock
from time import monotonic, time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from . import inbox_sources as sources
from . import config, leads, mail_import, store
from .inbox_calendar import InboxProblem
from .hosted_access import is_hosted, require_owner

router = APIRouter(prefix="/api/intake")
_MAX_ENCODED = 4 * ((mail_import.MAX_BYTES + 2) // 3)
_PREVIEW_TTL = 15 * 60
_PREVIEW_LIMIT = 24
_PROVENANCE = {
    "links": "Owner-pasted link",
    "whatsapp": "Pasted from WhatsApp",
    "linkedin": "Pasted from LinkedIn",
    "eml": "Selected email file",
    "gmail": "Gmail label",
    "telegram": "Owner-forwarded Telegram message",
    "instagram": "Instagram hashtag search",
    "x": "X recent search",
}
_PROVIDER_HELP = {
    "gmail": "Check Gmail read access and the name of the custom label.",
    "telegram": "Check the dedicated Telegram bot and your owner ID.",
    "instagram": "Check the Instagram hashtag and approved app access.",
    "x": "Check the X search query, API access and quota.",
}


class PreviewRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    source: Literal["links", "whatsapp", "linkedin", "eml", "gmail", "telegram", "instagram", "x"]
    value: str
    live: bool = False


class Selection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    token: str = Field(pattern=r"^[a-zA-Z0-9_-]{32}$")
    indices: list[int] = Field(min_length=1, max_length=mail_import.MAX_LINKS)


@dataclass(frozen=True)
class _Pending:
    expires: float
    origin: str
    source: str
    items: tuple[sources.Signal, ...]


_lock = Lock()
_pending: OrderedDict[str, _Pending] = OrderedDict()
_PENDING_TABLE = """CREATE TABLE IF NOT EXISTS hosted_intake_previews (
    token_hash TEXT PRIMARY KEY, expires REAL NOT NULL, origin TEXT NOT NULL,
    source TEXT NOT NULL, items_json TEXT NOT NULL
)"""


def _persist_preview(token, origin, source, items):
    """Only normalized selected links survive a cold start, never original messages."""
    now = time()
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(_PENDING_TABLE)
        conn.execute("DELETE FROM hosted_intake_previews WHERE expires<=?", (now,))
        count = conn.execute("SELECT COUNT(*) FROM hosted_intake_previews").fetchone()[0]
        if count >= _PREVIEW_LIMIT:
            conn.execute("""DELETE FROM hosted_intake_previews WHERE token_hash IN (
                SELECT token_hash FROM hosted_intake_previews ORDER BY expires,token_hash LIMIT ?)
                """, (count - _PREVIEW_LIMIT + 1,))
        conn.execute("INSERT INTO hosted_intake_previews VALUES(?,?,?,?,?)", (
            hashlib.sha256(token.encode()).hexdigest(), now + _PREVIEW_TTL,
            origin, source, json.dumps([asdict(item) for item in items]),
        ))


def _save_hosted(selection, origin):
    digest = hashlib.sha256(selection.token.encode()).hexdigest()
    try:
        with store.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_PENDING_TABLE)
            record = conn.execute("""SELECT * FROM hosted_intake_previews
                                     WHERE token_hash=? AND origin=? AND expires>?""",
                                  (digest, origin, time())).fetchone()
            if record is None:
                raise HTTPException(409, "Preview expired or already saved. Preview this source again.")
            items = [sources.Signal(**item) for item in json.loads(record["items_json"])]
            indices = selection.indices
            if len(set(indices)) != len(indices) or min(indices) < 0 or max(indices) >= len(items):
                raise HTTPException(422, "Choose distinct links from this preview.")
            added = 0
            for index in indices:
                item = items[index]
                added += leads.add_signal(conn, kind=item.kind, title=f"{item.platform} research lead",
                                          url=item.url, source=_PROVENANCE[record["source"]])
            # Consumption and insertion commit together. A failed batch can be retried.
            conn.execute("DELETE FROM hosted_intake_previews WHERE token_hash=?", (digest,))
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        raise HTTPException(503, "Could not save these links. Try again after storage is available.") from None
    return {"added": added, "skipped": len(indices) - added}


async def _payload(request, model, limit):
    # The workspace middleware already validates Host and any supplied Origin.
    # Require a browser origin here, even for previews, and exclude remote proxies.
    await leads.local_action(request)
    if is_hosted():
        require_owner(request)
        local = True
    else:
        host = request.url.hostname
        try:
            local = host == "localhost" or ip_address(host).is_loopback
        except ValueError:
            local = False
    if not local or not request.headers.get("origin"):
        raise HTTPException(403, "Use the Sources page on this computer.")
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Submit JSON from the Sources page.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "The intake is too large. Choose a smaller batch.")
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValidationError:
        # FastAPI's default validation response could echo private message text.
        raise HTTPException(422, "Check the source and selection, then try again.") from None


def _email_links(messages):
    return sources.collect(
        url for raw in messages for _, url in mail_import.inspect_message(raw).links
    )


def _read(payload):
    source, value = payload.source, payload.value
    if source in {"links", "whatsapp", "linkedin"}:
        if len(value.encode()) > 65_536:
            raise HTTPException(413, "Paste up to 64 KiB of links at a time.")
        return sources.collect(sources.text_links(value)), False
    if source == "eml":
        if len(value) > _MAX_ENCODED:
            raise HTTPException(413, "Select an email file no larger than 2 MB.")
        return _email_links([base64.b64decode(value, validate=True)]), False

    if source not in _PROVIDER_HELP or not payload.live:
        raise HTTPException(403, "Confirm the provider request to preview this source.")
    if source == "telegram":
        if value:
            raise HTTPException(422, "Telegram intake uses the configured owner and bot.")
        return sources.telegram_signals(sources.request, 100), False
    if source == "x":
        if not config.X_SEARCH_ENABLED:
            raise HTTPException(403, config.X_SEARCH_NOTICE)
        return sources.x_signals(sources.request, value, 10), False
    if source == "instagram":
        return sources.instagram_signals(sources.request, value, 10), False
    if not re.fullmatch(r"[^\x00-\x1f\x7f]{1,225}", value):
        raise HTTPException(422, "Enter a custom Gmail label.")
    token = sources.google_access_token(sources.request, "JOBFINDER_GMAIL_OAUTH_FILE", sources.GMAIL_SCOPE)
    messages, more = sources.gmail_messages(sources.request, value, 10, token)
    return _email_links(messages), more


@router.post("/preview")
async def preview(request: Request):
    payload = await _payload(request, PreviewRequest, _MAX_ENCODED + 1024)
    try:
        items, more = await run_in_threadpool(_read, payload)
    except InboxProblem:
        # Never relay upstream response contents, credentials or request URLs.
        detail = _PROVIDER_HELP.get(payload.source, "Try a smaller batch of public links.")
        raise HTTPException(422, f"Preview failed. {detail}") from None
    except (ValueError, OSError, RecursionError, MessageError, OverflowError, TypeError):
        raise HTTPException(422, "Could not read this input. Check the file or provider settings.") from None

    token = token_urlsafe(24)
    more = more or len(items) > mail_import.MAX_LINKS
    items = items[:mail_import.MAX_LINKS]
    if items:
        if is_hosted():
            try:
                await run_in_threadpool(_persist_preview, token, request.headers["origin"], payload.source, items)
            except (sqlite3.Error, OSError, ValueError):
                raise HTTPException(503, "Could not save this preview. Try again after storage is available.") from None
        else:
            with _lock:
                now = monotonic()
                while _pending and (len(_pending) >= _PREVIEW_LIMIT or next(iter(_pending.values())).expires <= now):
                    _pending.popitem(last=False)
                _pending[token] = _Pending(now + _PREVIEW_TTL, request.headers["origin"], payload.source, items)
    return {"token": token, "items": items, "more": more}


def _save(selection, origin):
    if is_hosted():
        return _save_hosted(selection, origin)
    with _lock:
        record = _pending.get(selection.token)
        if not record or record.origin != origin or record.expires <= monotonic():
            raise HTTPException(409, "Preview expired or already saved. Preview this source again.")
        indices = selection.indices
        if len(set(indices)) != len(indices) or min(indices) < 0 or max(indices) >= len(record.items):
            raise HTTPException(422, "Choose distinct links from this preview.")
        del _pending[selection.token]

    try:
        with store.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            added = 0
            for index in indices:
                item = record.items[index]
                added += leads.add_signal(
                    conn, kind=item.kind, title=f"{item.platform} research lead",
                    url=item.url, source=_PROVENANCE[record.source],
                )
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(503, "Could not save these links. Check local storage and preview again.") from None
    return {"added": added, "skipped": len(indices) - added}


@router.post("/save")
async def save(request: Request):
    selection = await _payload(request, Selection, 4096)
    return await run_in_threadpool(_save, selection, request.headers["origin"])
