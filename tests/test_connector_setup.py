"""Local browser to worker checks with fictional credentials and injected providers."""

from __future__ import annotations

import base64
import hashlib
import os
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
import pytest

from jobfinder import config, connector_setup, connector_vault as vault
from jobfinder import inbox_sources as sources, mail_digest, notify, provider_setup_service as service
from jobfinder.connection_providers import NotionSettings, WhatsAppSettings
from jobfinder.web import app

ORIGIN = "http://127.0.0.1:8765"
BASE = "/api/connector-setup"
HEADERS = {"Origin": ORIGIN, "X-RoleTrail": "local"}
TOKEN = "fictional-only-token"
IN_BOT = "1234567890:fixture_secret0"
OUT_BOT = "1234567891:fixture_secret1"
UUID = "0b1d0630-aa76-46c5-9a8a-2c1632f10c27"


@pytest.fixture
def user(tmp_path, monkeypatch):
    for k in [*vault.OWNER, "JOBFINDER_GMAIL_OAUTH_FILE", "JF_WHATSAPP_ENABLED", "JF_NOTION_ENABLED"]:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with connector_setup._lock:
        connector_setup._reset()
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 34567), headers=HEADERS) as client:
        yield client


def action(user, provider, verb, body=None):
    return user.post(f"{BASE}/{provider}/{verb}", json={} if body is None else body)


def save(user, name, **fields):
    return action(user, name, "save", {"fields": fields})


def test_read_setup_save_verify_forget_and_worker_restart(user, monkeypatch, offline_x_search):
    assert not vault.directory().exists()
    items = user.get(BASE).json()["connectors"]
    assert {p["id"] for p in items} == set(service.SPECS)
    assert not any(p["configured"] for p in items)
    assert not vault.directory().exists()
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", "fallback-x-token")
    saved = save(user, "x", token=TOKEN)
    assert saved.status_code == 200 and TOKEN not in saved.text
    assert saved.json()["configured"] and saved.json()["managed"]
    assert saved.json()["verification"] == "untested"
    code = """import sys
from pathlib import Path
from jobfinder import connector_vault as vault, config
vault.directory = lambda: Path(sys.argv[1])
assert config.env("JOBFINDER_X_BEARER_TOKEN") == "fictional-only-token"
"""
    subprocess.run([sys.executable, "-c", code, str(vault.directory())], cwd=config.ROOT, check=True)
    if os.name == "posix":
        assert not vault.directory().stat().st_mode & 0o077
        assert not (vault.directory() / "connections.sqlite3").stat().st_mode & 0o077
    else:
        assert TOKEN.encode() not in (vault.directory() / "connections.sqlite3").read_bytes()

    calls = []

    def probe(name, method, url, **kwargs):
        calls.append(method)
        assert url == sources.X_SEARCH and kwargs["headers"] == {"Authorization": "Bearer " + TOKEN}
        return {"meta": {"result_count": 0}}

    monkeypatch.setattr(sources, "request", probe)
    checked = action(user, "x", "verify")
    assert checked.json()["verification"] == "verified" and checked.json()["checked_at"]
    assert calls == ["GET"] and TOKEN not in checked.text
    assert service.status("x")["verification"] == "verified"
    assert save(user, "x", token="replacement-fixture").json()["verification"] == "untested"
    forgot = action(user, "x", "clear").json()
    assert forgot["configured"] and not forgot["managed"] and forgot["checked_at"] is None
    assert config.env("JOBFINDER_X_BEARER_TOKEN") == "fallback-x-token"


def test_loopback_origin_header_size_and_sensitive_error_handling(user, monkeypatch, offline_x_search):
    url = BASE + "/x/save"
    for headers in ({"Origin": "null"}, {"Origin": "http://localhost:8765"}, {"X-RoleTrail": ""},
                    {"Sec-Fetch-Site": "cross-site"}, {"Host": "example.invalid"}):
        r = user.post(url, headers=headers, json={"fields": {"token": TOKEN}})
        assert r.status_code in (400, 403)
    with TestClient(app, base_url=ORIGIN, client=("192.0.2.1", 50000), headers=HEADERS) as remote:
        assert remote.get(BASE).status_code == 403
        assert remote.post(url, json={"fields": {"token": TOKEN}}).status_code == 403
    assert user.post(url, content="x").status_code == 415
    assert user.post(url, json={"fields": {"token": "a" * 18000}}).status_code == 413
    assert save(user, "x", token=TOKEN, callback="https://example.invalid").status_code == 422
    out = save(user, "x", token={"secret": TOKEN})
    assert out.status_code == 422 and TOKEN not in out.text
    assert not vault.directory().exists()
    save(user, "x", token=TOKEN)

    def refuse(*args, **kwargs):
        raise sources.InboxProblem("private provider detail " + TOKEN)

    monkeypatch.setattr(sources, "request", refuse)
    failed = action(user, "x", "verify")
    assert failed.json()["verification"] == "failed" and TOKEN not in failed.text


def test_accounts_share_existing_clients_and_restrict_destinations(user, monkeypatch):
    inputs = {
        "telegram": dict(token=IN_BOT, owner_id="123"),
        "telegram_alerts": dict(token=OUT_BOT, chat_id="456"),
        "notion": dict(token=TOKEN, source_id=UUID),
        "whatsapp": dict(token=TOKEN, phone_id="12345", owner_number="+15555552000"),
        "instagram": dict(token=TOKEN, user_id="6789"),
        "email": dict(provider="gmail", owner="owner@example.test", username="sender@example.test",
                      password="fixture password"),
    }
    assert save(user, "email", **{**inputs["email"], "provider": "127.0.0.1"}).status_code == 422
    assert save(user, "instagram", token=TOKEN, user_id="../me").status_code == 422
    for p, values in inputs.items():
        saved = save(user, p, **values)
        assert saved.status_code == 200 and saved.json()["verification"] == "untested"
    assert save(user, "telegram", token=OUT_BOT, owner_id="123").status_code == 422
    assert notify.configured(config) and notify._setting(config, "TELEGRAM_CHAT_ID") == "456"
    assert mail_digest.Settings.load().host == "smtp.gmail.com"
    assert WhatsAppSettings.load().template == "roletrail_owner_digest"
    assert NotionSettings.load().source == UUID
    assert not config.env("JF_WHATSAPP_ENABLED") and not config.env("JF_NOTION_ENABLED")
    calls = []

    def transport(name, method, url, **kwargs):
        calls.append((method, url))
        assert method == "GET"
        if url.endswith("/getMe"):
            return {"ok": True, "result": {"id": 1234567891 if OUT_BOT in url else 1234567890, "is_bot": True}}
        if url.endswith("/getChat"):
            return {"ok": True, "result": {"type": "private", "id": 456}}
        if url.endswith("/12345"):
            return {"id": "12345"}
        if url.endswith("/6789"):
            return {"id": "6789"}
        if url.endswith(UUID):
            schema = {k: {"type": v} for k, v in service.NOTION_FIELDS.items()}
            schema["Stage"]["select"] = {"options": [{"name": s} for s in service.NOTION_STAGES]}
            return {"properties": schema}
        raise AssertionError("Unexpected provider route")

    class FakeSMTP:
        def __init__(self, host, port, **kwargs):
            assert (host, port) == ("smtp.gmail.com", 465) and kwargs["context"].check_hostname

        def login(self, username, password):
            assert username == "sender@example.test" and password == "fixture password"

        def noop(self):
            return 250, b"ok"

        def close(self):
            pass

    monkeypatch.setattr(sources, "request", transport)
    monkeypatch.setattr(service.smtplib, "SMTP_SSL", FakeSMTP)
    for p in inputs:
        assert action(user, p, "verify").json()["verification"] == "verified"
    assert len(calls) == 6
    assert all("send" not in url and "getUpdates" not in url for _, url in calls)


def authorize(user):
    values = {"client_id": "fixture-client.apps.googleusercontent.com", "client_secret": TOKEN}
    response = action(user, "gmail", "authorize", {"fields": values})
    assert response.status_code == 200 and TOKEN not in response.text
    auth = urlsplit(response.json()["authorization_url"])
    assert (auth.scheme, auth.netloc) == ("https", "accounts.google.com")
    query = {k: v[0] for k, v in parse_qs(auth.query).items()}
    assert query["scope"] == sources.GMAIL_SCOPE and query["code_challenge_method"] == "S256"
    assert query["redirect_uri"] == ORIGIN
    return query


def test_reversible_google_desktop_grant_and_read_only_probe(user, monkeypatch):
    query = authorize(user)
    code = "4/fictional-code-only"
    denied = action(user, "gmail", "exchange", {"state": "z" * 43, "code": code})
    assert denied.status_code == 409
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 1234)) as browser:
        page = browser.get("/", params={"code": code, "state": query["state"]},
                           headers={"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate",
                                    "sec-fetch-dest": "document"})
        assert page.status_code == 200 and code not in page.text and query["state"] not in page.text
        assert page.headers["referrer-policy"] == "no-referrer" and page.headers["cache-control"] == "no-store"
        assert "history.replaceState" in page.text
        assert browser.get(BASE, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    calls = []

    def google(name, method, url, **kwargs):
        calls.append((method, url))
        if url == sources.GMAIL + "/profile":
            assert method == "GET" and kwargs["params"] == {"fields": "historyId"}
            return {"historyId": "123"}
        assert (method, url) == ("POST", sources.GOOGLE_OAUTH)
        form = kwargs["data"]
        assert form["client_secret"] == TOKEN
        if form["grant_type"] == "authorization_code":
            challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
            assert challenge == query["code_challenge"] and form["code"] == code
            assert form["redirect_uri"] == query["redirect_uri"]
        else:
            assert form["grant_type"] == "refresh_token" and form["refresh_token"] == "fictional-refresh"
        return {"token_type": "Bearer", "scope": sources.GMAIL_SCOPE, "access_token": "fictional-access",
                "refresh_token": "fictional-refresh"}

    monkeypatch.setattr(sources, "request", google)
    accepted = action(user, "gmail", "exchange", {"state": query["state"], "code": code})
    assert accepted.status_code == 200 and accepted.json()["verification"] == "untested"
    assert all(v not in accepted.text for v in ("fictional-access", "fictional-refresh", TOKEN, code))
    assert action(user, "gmail", "exchange", {"state": query["state"], "code": code}).status_code == 409
    assert action(user, "gmail", "verify").json()["verification"] == "verified"
    assert len(calls) == 3
    pending = authorize(user)
    assert not action(user, "gmail", "clear").json()["configured"]
    assert action(user, "gmail", "exchange", {"state": pending["state"], "code": code}).status_code == 409


def test_google_rejects_extra_scopes_and_superseded_grants(user, monkeypatch):
    first = authorize(user)
    second = authorize(user)
    body = {"state": first["state"], "code": "fixture-code"}
    assert action(user, "gmail", "exchange", body).status_code == 409
    monkeypatch.setattr(sources, "request", lambda *a, **k: {
        "scope": sources.GMAIL_SCOPE + " https://example.test/write", "access_token": "private-access",
        "token_type": "Bearer", "refresh_token": "private-refresh"})
    body["state"] = second["state"]
    rejected = action(user, "gmail", "exchange", body)
    assert rejected.status_code == 409 and "private-refresh" not in rejected.text
    assert not service.status("gmail")["configured"]


def test_read_only_probe_invalidates_receipt_if_external_credential_changes(user, monkeypatch, offline_x_search):
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", "fixture-token-one")
    monkeypatch.setattr(sources, "request", lambda *a, **k: {"meta": {"result_count": 0}})
    assert action(user, "x", "verify").json()["verification"] == "verified"
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", "fixture-token-two")
    state = service.status("x")
    assert state["configured"] and not state["managed"] and state["verification"] == "untested"


def test_in_flight_worker_keeps_one_coherent_delivery_account(user):
    save(user, "telegram_alerts", token=OUT_BOT, chat_id="456")
    with vault.snapshot("telegram_alerts"):
        assert config.env("TELEGRAM_BOT_TOKEN") == OUT_BOT
        save(user, "telegram_alerts", token=IN_BOT, chat_id="123")
        assert config.env("TELEGRAM_CHAT_ID") == "456"
    assert config.env("TELEGRAM_CHAT_ID") == "123"


def test_superseded_probe_cannot_overwrite_newer_result(user, monkeypatch, offline_x_search):
    save(user, "x", token=TOKEN)
    calls = []

    def interleave(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            assert service.verify("x")["verification"] == "verified"
            return {"errors": ["old probe failed"]}
        return {"meta": {"result_count": 0}}

    monkeypatch.setattr(sources, "request", interleave)
    assert action(user, "x", "verify").json()["verification"] == "verified"
    assert len(calls) == 2


def test_guard_holds_credential_snapshot_during_legacy_file_replacement(user, tmp_path, monkeypatch):
    import json
    creds = tmp_path / "fictional-gmail.json"
    monkeypatch.setenv("JOBFINDER_GMAIL_OAUTH_FILE", str(creds))
    values = {"client_id": "fake.apps.googleusercontent.com", "client_secret": TOKEN, "refresh_token": "fixture-before"}
    creds.write_text(json.dumps(values), encoding="utf-8")
    creds.chmod(0o600)
    original = service.auth_snapshot("gmail")
    with vault.using("gmail", original):
        creds.write_text(json.dumps({**values, "refresh_token": "fixture-after"}), encoding="utf-8")
        assert sources.google_credentials("JOBFINDER_GMAIL_OAUTH_FILE") == original
        assert service.auth_snapshot("gmail") != original
        with service.identity_guard("gmail", service.fingerprint(original)) as current:
            assert not current


def test_custom_terminal_mail_remains_configured_without_web_network_access(user, monkeypatch):
    monkeypatch.setenv("JF_SMTP_HOST", "example.invalid")
    monkeypatch.setenv("JF_OWNER_EMAIL", "owner@example.test")
    monkeypatch.setenv("JF_SMTP_PASSWORD", "test-pass")
    state = service.status("email")
    assert state["configured"] and not state["managed"] and not state["verify_supported"]
    assert "example.invalid" not in str(state)
    assert action(user, "email", "verify").status_code == 409



def test_only_active_google_return_opens_root_and_denial_cancels_attempt(user):
    query = authorize(user)
    headers = {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 1234)) as browser:
        assert browser.get("/", params={"code": "private-code", "state": "z" * 43},
                           headers=headers).status_code == 403
        assert browser.get("/", params={"code": "private-code", "state": query["state"]},
                           headers={**headers, "sec-fetch-dest": "iframe"}).status_code == 403
        denied = browser.get("/", params={"error": "access_denied", "state": query["state"]}, headers=headers)
        assert denied.status_code == 200 and "cancelled" in denied.text and query["state"] not in denied.text
        assert denied.headers["referrer-policy"] == "no-referrer"
    assert action(user, "gmail", "exchange", {"state": query["state"], "code": "fixture-code"}).status_code == 409
