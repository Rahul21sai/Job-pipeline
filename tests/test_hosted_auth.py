"""Hosted access fails closed before private routes or provider callbacks run."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from jobfinder import connector_setup, hosted_auth


ORIGIN = "https://roletrail.example"


def request(path="/", *, scheme="https", extra_headers=()):
    return Request({
        "type": "http", "http_version": "1.1", "method": "GET", "scheme": scheme,
        "path": path, "raw_path": path.encode(), "query_string": b"",
        "headers": [(b"host", b"roletrail.example"), *extra_headers],
        "server": ("roletrail.example", 443), "client": ("192.0.2.3", 44000),
    })


@pytest.fixture
def protected(monkeypatch):
    monkeypatch.setenv("JF_HOSTED", "1")
    monkeypatch.setenv("JF_AUTH_MODE", "vercel")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("JF_VERCEL_PROTECTION", "all")
    monkeypatch.setenv("JF_ALLOWED_ORIGINS", ORIGIN)


@pytest.mark.parametrize(("key", "value"), [
    ("JF_AUTH_MODE", ""), ("JF_AUTH_MODE", "headers"),
    ("VERCEL", ""), ("VERCEL", "0"),
    ("JF_VERCEL_PROTECTION", ""), ("JF_VERCEL_PROTECTION", "preview"),
])
def test_missing_platform_boundary_denies_even_spoofed_identity(protected, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    req = request(extra_headers=[
        (b"x-vercel-id", b"pretend-platform"),
        (b"x-vercel-authenticated-user-email", b"owner@example.invalid"),
        (b"x-forwarded-proto", b"https"),
    ])
    req.state.owner_authenticated = True
    response = hosted_auth.authorize(req, ORIGIN)
    assert response.status_code == 503
    assert req.state.owner_authenticated is False


@pytest.mark.parametrize("origin", [
    "", "http://roletrail.example", "https://*.example", "https://roletrail.example/",
    "https://owner@roletrail.example", "https://roletrail.example/path",
    "https://roletrail.example?token=secret", "https://roletrail.example#fragment",
    "https://roletrail.example:0", "https://roletrail.example:bad",
    ORIGIN + ",https://*.example",
])
def test_invalid_origin_configuration_fails_closed(protected, monkeypatch, origin):
    monkeypatch.setenv("JF_ALLOWED_ORIGINS", origin)
    req = request()
    assert hosted_auth.authorize(req, ORIGIN).status_code == 503
    assert not req.state.owner_authenticated


@pytest.mark.parametrize(("scheme", "origin"), [
    ("http", ORIGIN), ("https", "https://attacker.example"), ("https", None),
])
def test_wrong_request_origin_or_transport_is_not_owner(protected, scheme, origin):
    req = request(scheme=scheme)
    assert hosted_auth.authorize(req, origin).status_code == 403
    assert not req.state.owner_authenticated


def test_only_configured_https_platform_request_gets_owner_flag(protected):
    req = request()
    assert hosted_auth.authorize(req, ORIGIN) is None
    assert req.state.owner_authenticated is True


def test_local_mode_does_not_assert_hosted_identity(monkeypatch):
    monkeypatch.delenv("JF_HOSTED", raising=False)
    req = request(scheme="http")
    assert hosted_auth.authorize(req, None) is None
    assert req.state.owner_authenticated is False


def test_hosted_gmail_never_starts_or_exchanges_desktop_oauth(protected, monkeypatch):
    req = request("/api/connector-setup/gmail/authorize")
    assert hosted_auth.authorize(req, ORIGIN) is None

    def unexpected(*args, **kwargs):
        pytest.fail("Desktop OAuth provider or temporary state was accessed in hosted mode")

    monkeypatch.setattr(connector_setup, "_fields", unexpected)
    monkeypatch.setattr(connector_setup.sources, "request", unexpected)
    for action in (connector_setup.authorize, connector_setup.exchange):
        with pytest.raises(HTTPException) as error:
            asyncio.run(action(req))
        assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        connector_setup.callback(req)
    assert error.value.status_code == 422
    assert connector_setup.gmail_return(req) is False


def test_hosted_connector_routes_require_authenticated_owner_state(protected):
    req = request()
    with pytest.raises(HTTPException) as error:
        connector_setup._origin(req)
    assert error.value.status_code == 403
    assert hosted_auth.authorize(req, ORIGIN) is None
    assert connector_setup._origin(req) == ORIGIN


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/"), ("GET", "/workbench"), ("GET", "/resume"),
    ("GET", "/profile"), ("GET", "/api/profile"),
    ("GET", "/api/jobs"), ("GET", "/api/applications"),
    ("GET", "/api/tracker/export.csv"), ("GET", "/api/pdf/1"),
    ("GET", "/api/resume/master"), ("GET", "/api/connector-setup"),
    ("GET", "/api/autofill/profile"), ("GET", "/api/collection"),
    ("GET", "/api/agent/state"), ("GET", "/api/task/find"),
    ("GET", "/autofill/extension.zip"),
    ("POST", "/api/find"), ("POST", "/api/tailor"),
    ("POST", "/api/application-email/send"),
    ("POST", "/api/connector-setup/gmail/authorize"),
    ("POST", "/api/connector-setup/gmail/exchange"),
    ("GET", "/api/connector-setup/gmail/callback?code=fixture&state=fixture"),
])
def test_private_routes_require_platform_boundary_before_access(protected, monkeypatch, method, path):
    from jobfinder import store
    from jobfinder.web import app

    monkeypatch.delenv("JF_VERCEL_PROTECTION")

    def forbidden(*args, **kwargs):
        pytest.fail("An unprotected hosted request reached private storage")

    monkeypatch.setattr(store, "session", forbidden)
    # Do not enter lifespan: this checks the actual request boundary independently
    # of any scheduler or database setup.
    client = TestClient(app, base_url=ORIGIN)
    response = client.request(method, path, headers={"Origin": ORIGIN})
    assert response.status_code == 503
    assert response.headers["Cache-Control"] == "no-store"
    assert "Protect all Vercel deployments" in response.text


@pytest.mark.parametrize(("headers", "status"), [
    ({"Host": "attacker.example"}, 400),
    ({"Host": "roletrail.example.attacker.example"}, 400),
    ({"Origin": "https://attacker.example"}, 403),
    ({"Origin": "null"}, 403),
    ({"Sec-Fetch-Site": "cross-site"}, 403),
    ({"Sec-Fetch-Site": "same-site"}, 403),
    ([("Origin", ORIGIN), ("Origin", ORIGIN)], 403),
])
def test_platform_mode_keeps_host_and_csrf_checks(protected, monkeypatch, headers, status):
    from jobfinder import store
    from jobfinder.web import app

    def forbidden(*args, **kwargs):
        pytest.fail("A cross-origin hosted request reached private storage")

    monkeypatch.setattr(store, "session", forbidden)
    client = TestClient(app, base_url=ORIGIN)
    assert client.get("/api/profile", headers=headers).status_code == status
    assert client.post("/api/find", headers=headers).status_code == status


def test_hosted_google_return_cannot_bypass_global_gate(protected, monkeypatch):
    from jobfinder.web import app
    from jobfinder import web

    monkeypatch.delenv("JF_AUTH_MODE")

    def forbidden(*args, **kwargs):
        pytest.fail("A hosted request reached the desktop Google callback")

    monkeypatch.setattr(web, "gmail_callback", forbidden)
    client = TestClient(app, base_url=ORIGIN)
    response = client.get("/?code=fixture&state=" + "A" * 43)
    assert response.status_code == 503
    response = client.get("/?code=fixture&state=" + "A" * 43, headers={
        "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document",
    })
    assert response.status_code == 403
