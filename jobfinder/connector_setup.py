"""Loopback-only account setup. Credential values are write-only to the browser."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
from ipaddress import ip_address
import json
import re
import secrets
import sqlite3
from threading import Lock
from time import monotonic
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from . import connector_vault as vault
from . import inbox_sources as sources
from . import provider_setup_service as setup
from . import database

router = APIRouter(prefix="/api/connector-setup", include_in_schema=False)
CALLBACK = "/api/connector-setup/gmail/callback"
_PERMISSION_ERRORS = (OSError, sqlite3.Error)


def _origin(request):
    if database.hosted():
        from .hosted_access import require_owner
        return require_owner(request)
    hosts = request.headers.getlist("host")
    if len(hosts) != 1 or not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", hosts[0]):
        raise HTTPException(403, "Open account settings on the loopback address of this computer.")
    try:
        if (not request.client or not ip_address(request.client.host).is_loopback
                or request.url.scheme not in {"http", "https"}):
            raise ValueError
        port = request.url.port
        if port == 0:
            raise ValueError
    except ValueError:
        raise HTTPException(403, "Account setup requires a local browser connection.") from None
    host = hosts[0].split("]")[0] + "]" if hosts[0].startswith("[") else hosts[0].partition(":")[0]
    default = 80 if request.url.scheme == "http" else 443
    authority = host if port in (None, default) else f"{host}:{port}"
    return f"{request.url.scheme}://{authority}"


async def _body(request):
    origin = _origin(request)
    if request.headers.getlist("origin") != [origin] or request.headers.getlist("x-roletrail") != ["local"]:
        raise HTTPException(403, "Use account settings on this device.")
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Submit the account settings form.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 16_384:
            raise HTTPException(413, "Account settings exceed the size limit.")
        data.extend(chunk)
    try:
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (UnicodeError, ValueError, RecursionError):
        raise HTTPException(422, "Check the account settings form.") from None


def _fields(provider, body):
    if set(body) != {"fields"}:
        raise HTTPException(422, "Submit the complete account settings form.")
    try:
        return setup.validate(provider, body["fields"])
    except setup.Invalid as error:
        raise HTTPException(422, str(error)) from None


def _only_empty(body):
    if body:
        raise HTTPException(422, "Use the account settings action on this device.")


def _provider(provider):
    if provider not in setup.SPECS:
        raise HTTPException(404, "Unknown connector.")


def _private(function, *args):
    try:
        return function(*args)
    except _PERMISSION_ERRORS:
        raise HTTPException(503, "Cannot access private connector settings. Check the owner folder and retry.") from None


@router.get("")
def overview(request: Request):
    _origin(request)
    return {"connectors": [_private(setup.status, p) for p in setup.SPECS]}


@router.post("/{provider}/save")
async def save(provider: str, request: Request):
    _provider(provider)
    body = await _body(request)
    if provider == "gmail":
        raise HTTPException(422, "Connect Gmail using the Google authorization flow.")
    values = _fields(provider, body)
    try:
        _private(vault.replace, provider, values)
    except ValueError:
        raise HTTPException(422, "Choose separate Telegram bots for intake and alerts.") from None
    return _private(setup.status, provider)


@router.post("/{provider}/verify")
async def verify(provider: str, request: Request):
    _provider(provider)
    _only_empty(await _body(request))
    try:
        return await run_in_threadpool(_private, setup.verify, provider)
    except setup.Invalid as error:
        raise HTTPException(409, str(error)) from None


@router.post("/{provider}/clear")
async def clear(provider: str, request: Request):
    _provider(provider)
    _only_empty(await _body(request))
    if provider == "gmail":
        with _lock:
            _reset()
            _private(vault.forget, provider)
    else:
        _private(vault.forget, provider)
    return _private(setup.status, provider)


@dataclass(frozen=True, repr=False)
class Grant:
    origin: str
    expires: float
    fields: dict = field(repr=False)
    verifier: str = field(repr=False)
    generation: int = 0


_lock = Lock()
_pending = {}
_generation = 0


def _reset():
    global _generation
    _generation += 1
    _pending.clear()


@router.post("/gmail/authorize")
async def authorize(request: Request):
    origin = _origin(request)
    if database.hosted():
        raise HTTPException(422, "Hosted Gmail authorization requires a Web OAuth client and a durable callback. Use the local app for Desktop authorization.")
    values = _fields("gmail", await _body(request))
    if request.url.scheme != "http" or request.url.hostname not in {"127.0.0.1", "::1"}:
        raise HTTPException(422, "Open RoleTrail at http://127.0.0.1 on this app's port for Google Desktop authorization.")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    with _lock:
        _reset()
        _pending[state] = Grant(origin, monotonic() + 600, values, verifier, _generation)
    params = {"client_id": values["client_id"], "scope": sources.GMAIL_SCOPE, "redirect_uri": origin,
              "response_type": "code", "access_type": "offline", "prompt": "consent",
              "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    return {"authorization_url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)}


_CALLBACK_HTML = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="referrer" content="no-referrer"><title>Connect Gmail · RoleTrail</title>
<main><h1>Connect Gmail</h1><p id="status" role="status">Completing Google authorization…</p>
<a href="/settings/connections#gmail">Return to account settings</a></main>
<script nonce="NONCE">
(async () => {
 const params = new URLSearchParams(location.search);
 history.replaceState(null, '', location.pathname);
 const status = document.getElementById('status');
 if (!params.get('code') || !params.get('state') || params.get('error')) {
   status.textContent = 'Authorization was cancelled or incomplete.'; return;
 }
 try {
   const response = await fetch('/api/connector-setup/gmail/exchange', {
     method:'POST', headers:{'Content-Type':'application/json','X-RoleTrail':'local'},
     body:JSON.stringify({code:params.get('code'),state:params.get('state')})});
   if (response.ok) { location.replace('/settings/connections#gmail'); return; }
 } catch (_) {}
 status.textContent = 'Could not complete Gmail setup. Return to account settings and try again.';
})();
</script></html>"""


def gmail_return(request):
    """Google Desktop clients return to the loopback origin, without a custom path."""
    if database.hosted():
        return False
    if request.method != "GET" or request.url.path != "/" or len(request.scope["query_string"]) > 8192:
        return False
    params = request.query_params
    states = params.getlist("state")
    if len(states) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", states[0]):
        return False
    if len(params.getlist("code")) + len(params.getlist("error")) != 1:
        return False
    with _lock:
        pending = _pending.get(states[0])
        if not pending or pending.expires <= monotonic():
            return False
    try:
        return pending.origin == _origin(request)
    except HTTPException:
        return False


@router.get("/gmail/callback", response_class=HTMLResponse)
def callback(request: Request):
    origin = _origin(request)
    if database.hosted():
        raise HTTPException(422, "Desktop Gmail callbacks are available only in the local app.")
    if request.query_params.get("error"):
        state = request.query_params.get("state", "")
        with _lock:
            pending = _pending.get(state)
            if pending and pending.origin == origin:
                del _pending[state]
    nonce = secrets.token_urlsafe(16)
    return HTMLResponse(_CALLBACK_HTML.replace("NONCE", nonce), headers={
        "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.post("/gmail/exchange")
async def exchange(request: Request):
    if database.hosted():
        _origin(request)
        raise HTTPException(422, "Desktop Gmail authorization is available only in the local app.")
    body = await _body(request)
    state, code = body.get("state"), body.get("code")
    if (set(body) != {"state", "code"} or not isinstance(state, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}", state) or not sources._token(code)):
        raise HTTPException(422, "Invalid Google authorization response.")
    with _lock:
        pending = _pending.get(state)
        if not pending or pending.expires <= monotonic() or pending.origin != _origin(request):
            raise HTTPException(409, "Authorization expired or belongs to a different session.")
        del _pending[state]
    form = {**pending.fields, "grant_type": "authorization_code", "code": code,
            "code_verifier": pending.verifier, "redirect_uri": pending.origin}
    try:
        result = await run_in_threadpool(sources.request, "Google OAuth", "POST", sources.GOOGLE_OAUTH, data=form)
    except sources.InboxProblem:
        raise HTTPException(409, "Google did not complete authorization. Reconnect from account settings.") from None
    refresh = result.get("refresh_token")
    scope = result.get("scope")
    if (not isinstance(scope, str) or scope.split() != [sources.GMAIL_SCOPE]
            or str(result.get("token_type")).lower() != "bearer"
            or not sources._token(result.get("access_token")) or not sources._token(refresh)):
        raise HTTPException(409, "Google must grant offline access with exactly the Gmail read-only scope.")
    with _lock:
        if pending.generation != _generation or pending.expires <= monotonic():
            raise HTTPException(409, "Authorization was superseded. Start a new connection.")
        _private(vault.replace, "gmail", {**pending.fields, "refresh_token": refresh})
    return _private(setup.status, "gmail")
