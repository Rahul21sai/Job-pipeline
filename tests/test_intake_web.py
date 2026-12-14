"""Browser intake exercises the existing CLI adapters with fictional provider responses."""

import base64
import sqlite3

from fastapi.testclient import TestClient
import pytest

from jobfinder import config, intake_web, leads, store
from jobfinder import inbox_sources as sources
from jobfinder.web import app

ORIGIN = "http://127.0.0.1:8765"
HEADERS = {"Origin": ORIGIN, "X-RoleTrail": "local"}
PREVIEW = "/api/intake/preview"
SAVE = "/api/intake/save"
POSTING = "https://www.linkedin.com/jobs/view/123456/"
IG = "https://www.instagram.com/reel/ABCdef1234/"
X = "https://x.com/i/web/status/1874162"
MESSAGE = (
    "From: hidden@example.invalid\r\nSubject: private-alert\r\n\r\n"
    f"Private note {POSTING}?trk=personal\r\n"
).encode()


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "isolated.db")
    monkeypatch.setattr(intake_web, "_pending", intake_web.OrderedDict())
    with TestClient(app, base_url=ORIGIN, headers=HEADERS) as session:
        yield session


def preview(client, source, value="", **kwargs):
    response = client.post(PREVIEW, json={"source": source, "value": value, **kwargs})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_preview_sanitizes_and_selection_survives_no_redirects(client):
    value = (
        f"Private note {POSTING}?trk=personal {IG}?utm_source=private "
        f"https://in.linkedin.com/jobs/view/a-role-123456?source=private "
        "https://x.com/owner/status/1874162?ref=secret https://127.0.0.1:22/viewjob "
        "https://x.com@evil.invalid/i/status/7654321 https://t.me/+invite "
        "https://redirect.invalid/?next=https://www.linkedin.com/jobs/view/555555/"
    )
    result = preview(client, "whatsapp", value)
    assert result["items"] == [
        {"kind": "other", "platform": "LinkedIn", "url": POSTING},
        {"kind": "social", "platform": "Instagram", "url": IG},
        {"kind": "social", "platform": "X", "url": X},
    ]
    assert result["more"] is False
    assert "private" not in repr(intake_web._pending).lower()
    assert not config.DB_PATH.exists()
    selection = {"token": result["token"], "indices": [0, 2]}
    assert client.post(SAVE, json=selection).json() == {"added": 2, "skipped": 0}
    assert client.post(SAVE, json=selection).status_code == 409
    for source in ("linkedin", "links"):
        repeat = preview(client, source, POSTING)
        res = client.post(SAVE, json={"token": repeat["token"], "indices": [0]})
        assert res.json() == {"added": 0, "skipped": 1}
    with store.session() as conn:
        rows = conn.execute("SELECT url, source FROM research_signals ORDER BY id")
        assert [tuple(row) for row in rows] == [
            (POSTING, "Pasted from WhatsApp"), (X, "Pasted from WhatsApp")
        ]
        for table in ("jobs", "market_catalog", "applications"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_origin_loopback_header_and_size_checks(client, monkeypatch):
    payload = {"source": "links", "value": POSTING}
    for header in ({"Origin": "null"}, {"Origin": "http://localhost:8765"},
                   {"Sec-Fetch-Site": "cross-site"}, {"X-RoleTrail": "no"}):
        assert client.post(PREVIEW, json=payload, headers=header).status_code == 403
    with TestClient(app, base_url=ORIGIN) as other:
        assert other.post(PREVIEW, json=payload, headers={"X-RoleTrail": "local"}).status_code == 403
    remote = "https://proxy.example"
    monkeypatch.setenv("JF_ALLOWED_ORIGINS", remote)
    assert client.post(remote + PREVIEW, json=payload, headers={"Origin": remote}).status_code == 403
    assert client.post(PREVIEW, data=payload).status_code == 415
    assert client.post(PREVIEW, json={"source": "links", "value": "a" * 65_537}).status_code == 413
    assert client.post(PREVIEW, json={"source": "eml", "value": "a" * 2_700_000}).status_code == 413
    assert client.post(SAVE, json={"indices": [0] * 2500}).status_code == 413
    bad = client.post(PREVIEW, json={"source": "other", "value": "secret"})
    assert bad.status_code == 422 and "secret" not in bad.text
    assert not config.DB_PATH.exists()


def test_token_expiry_scope_eviction_and_invalid_selections(client, monkeypatch):
    monkeypatch.setattr(intake_web, "_PREVIEW_LIMIT", 1)
    now = 1234
    monkeypatch.setattr(intake_web, "monotonic", lambda: now)
    old = preview(client, "links", POSTING)["token"]
    token = preview(client, "links", IG)["token"]
    assert client.post(SAVE, json={"token": old, "indices": [0]}).status_code == 409
    for indices in ([], [False], [0.0], ["0"], [0, 0], [-1], [1]):
        assert client.post(SAVE, json={"token": token, "indices": indices}).status_code == 422
    selection = {"token": token, "indices": [0]}
    assert client.post(SAVE, json={**selection, "url": POSTING}).status_code == 422
    other = "http://localhost:8765"
    assert client.post(other + SAVE, json=selection, headers={"Origin": other}).status_code == 409
    now += 900
    assert client.post(SAVE, json=selection).status_code == 409
    assert not config.DB_PATH.exists()


def test_save_rolls_back_failure_in_a_batch(client, monkeypatch):
    token = preview(client, "links", f"{IG} {POSTING}")["token"]
    original = leads.add_signal

    def insert(conn, **kwargs):
        if kwargs["url"] == POSTING:
            raise sqlite3.DatabaseError("private location")
        return original(conn, **kwargs)

    monkeypatch.setattr(leads, "add_signal", insert)
    response = client.post(SAVE, json={"token": token, "indices": [0, 1]})
    assert response.status_code == 503 and "private location" not in response.text
    with store.session() as conn:
        leads.prepare(conn)
        assert conn.execute("SELECT COUNT(*) FROM research_signals").fetchone()[0] == 0


@pytest.mark.parametrize("source", ["gmail", "x", "instagram", "telegram"])
def test_live_access_requires_explicit_permission(client, monkeypatch, source):
    monkeypatch.setattr(sources, "request", lambda *_a, **_kw: pytest.fail("unexpected request"))
    for option in ({}, {"live": False}, {"live": 1}, {"live": "true"}):
        result = client.post(PREVIEW, json={"source": source, "value": "private", **option})
        assert result.status_code in (403, 422) and "private" not in result.text
    assert not config.DB_PATH.exists()


def test_live_adapters_with_fictional_owner_and_public_posts(client, monkeypatch, offline_x_search):
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", "test-token")
    monkeypatch.setenv("JOBFINDER_TELEGRAM_INTAKE_TOKEN", "11:test-token-telegram")
    monkeypatch.setenv("JOBFINDER_TELEGRAM_OWNER_ID", "11")
    monkeypatch.setenv("JOBFINDER_INSTAGRAM_ACCESS_TOKEN", "test-token")
    monkeypatch.setenv("JOBFINDER_INSTAGRAM_USER_ID", "11")

    def message(owner, text):
        return {"message": {"chat": {"type": "private", "id": owner},
                            "from": {"id": owner, "is_bot": False}, "text": text}}

    def http(provider, method, url, **options):
        assert method == "GET"
        if provider == "X API":
            assert options["params"]["query"] == "hiring backend"
            return {"data": [{"id": "1874162", "text": f"See {POSTING}"}]}
        if provider == "Instagram":
            if url.endswith("/ig_hashtag_search"):
                assert options["params"]["q"] == "blrjobs"
                return {"data": [{"id": "13"}]}
            return {"data": [{"permalink": IG}, {"permalink": X}]}
        assert provider == "Telegram"
        return {"ok": True, "result": [message(22, X), message(11, IG)]}

    monkeypatch.setattr(sources, "request", http)
    for source, value, expected in (("x", "hiring backend", [X, POSTING]),
                                    ("instagram", "#blrjobs", [IG]), ("telegram", "", [IG])):
        result = preview(client, source, value, live=True)
        assert [row["url"] for row in result["items"]] == expected
    assert not config.DB_PATH.exists()
    monkeypatch.setattr(sources, "request", lambda *_a, **_kw: pytest.fail("refetched on save"))
    assert client.post(SAVE, json={"token": result["token"], "indices": [0]}).json()["added"] == 1


def test_email_file_and_label_return_links_only(client, monkeypatch):
    def fake_token(http, variable, scope):
        assert scope == sources.GMAIL_SCOPE
        return "fake-token"

    def fake_messages(http, label, limit, token):
        assert (label, limit, token) == ("Test alerts", 10, "fake-token")
        return [MESSAGE, MESSAGE], True

    monkeypatch.setattr(sources, "google_access_token", fake_token)
    monkeypatch.setattr(sources, "gmail_messages", fake_messages)
    result = preview(client, "gmail", "Test alerts", live=True)
    assert result["more"] is True
    assert result["items"] == [{"platform": "LinkedIn", "url": POSTING, "kind": "other"}]
    assert preview(client, "eml", base64.b64encode(MESSAGE).decode())["items"] == result["items"]
    assert client.post(PREVIEW, json={"source": "eml", "value": "bad-data"}).status_code == 422
    assert client.post(SAVE, json={"token": result["token"], "indices": [0]}).json()["added"] == 1
    for value in (b"private-alert", b"Private note", b"example.invalid", b"personal", b"Test alerts"):
        assert value not in repr(intake_web._pending).encode() + config.DB_PATH.read_bytes()


def test_link_count_boundary_and_no_links(client):
    assert preview(client, "links", "https://example.invalid/about")["items"] == []
    result = preview(client, "links", " ".join(f"https://x.com/hiring/status/{i}" for i in range(101)))
    assert len(result["items"]) == 100 and result["more"]


@pytest.mark.parametrize("failure", ["malformed", "transport", "provider"])
def test_live_preview_failure_cannot_echo_a_private_provider_response(client, monkeypatch, failure):
    monkeypatch.setenv("JOBFINDER_TELEGRAM_INTAKE_TOKEN", "11:test-token-telegram")
    monkeypatch.setenv("JOBFINDER_TELEGRAM_OWNER_ID", "11")

    def broken(provider, method, url, **options):
        if failure == "transport":
            raise OSError(f"connection failed for {url}")
        if failure == "provider":
            raise sources.InboxProblem(f"private error for {url}")
        return {"ok": True, "result": ["private error"]}

    monkeypatch.setattr(sources, "request", broken)
    response = client.post(PREVIEW, json={"source": "telegram", "value": "", "live": True})
    assert response.status_code == 422 and response.json()["detail"]
    assert "private error" not in response.text and "test-token" not in response.text
    assert not intake_web._pending and not config.DB_PATH.exists()


def test_no_remote_access_for_pasted_links_or_eml_even_with_live_flag(client, monkeypatch):
    monkeypatch.setattr(sources, "request", lambda *_a, **_kw: pytest.fail("unexpected request"))
    raw = base64.b64encode(MESSAGE).decode()
    for source, value in (("links", POSTING), ("whatsapp", POSTING), ("linkedin", POSTING), ("eml", raw)):
        result = preview(client, source, value, live=True)
        assert result["items"][0]["url"] == POSTING
    assert not config.DB_PATH.exists()
