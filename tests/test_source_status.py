"""Read-only inventory and notifications. All providers stay offline."""
from datetime import datetime, timedelta, timezone
import json
import os

from fastapi.testclient import TestClient
import pytest

from jobfinder import config, connections, inbox_sources, leads, mail_digest, notify
from jobfinder import store, workbench
from jobfinder.web import app
from jobfinder.discover import board_registry


@pytest.fixture
def client(tmp_path, monkeypatch):
    def no_provider(*args, **kwargs):
        pytest.fail("Status pages must never contact a provider.")

    for module, hook in ((inbox_sources, "request"), (connections, "send_whatsapp"),
                         (connections, "private_http"), (notify, "send"), (mail_digest, "_smtp")):
        monkeypatch.setattr(module, hook, no_provider)
    for var in ("GMAIL_OAUTH_FILE", "X_BEARER_TOKEN", "INSTAGRAM_USER_ID", "INSTAGRAM_ACCESS_TOKEN",
                "TELEGRAM_INTAKE_TOKEN", "TELEGRAM_OWNER_ID"):
        monkeypatch.delenv("JOBFINDER_" + var, raising=False)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "workspace.db")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setenv("JF_DIGEST_TZ", "Asia/Kolkata")
    with TestClient(app, base_url="http://127.0.0.1:8765") as http:
        yield http


@pytest.mark.parametrize("page", ["overview", "digest"])
def test_read_only_even_on_first_visit(client, page):
    route = "/api/sources/" + page
    response = client.get(route)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert client.post(route).status_code == 405
    assert client.get(route, headers={"Origin": "https://outside.test"}).status_code == 403
    assert client.get(route, headers={"Host": "outside.test"}).status_code == 400
    assert not config.DB_PATH.exists()
    data = response.json()
    if page == "overview":
        assert not data["history_unavailable"]
        assert data["scan"]["latest"] is None
        assert data["research"] == {"total": 0, "pending": 0, "recent": []}
        assert all(data["intake"][k]["state"] == "manual" for k in ("links", "whatsapp", "linkedin", "eml"))
        assert all(data["intake"][k]["state"] == "needs_setup" for k in ("gmail", "instagram", "telegram"))
        assert data["intake"]["x"]["state"] == "disabled"
    else:
        assert data["preview_only"] is True
        assert data["eligible"] == data["review"] == data["follow_ups"] == 0


def test_adapter_configuration_is_local_and_redacted(client, monkeypatch, tmp_path, offline_x_search):
    oauth = tmp_path / "private-oauth.json"
    oauth.write_text(json.dumps({"client_id": "secret_client", "client_secret": "secret_secret",
                                 "refresh_token": "secret_refresh"}), encoding="utf-8")
    oauth.chmod(0o600)
    for name, value in {
        "JOBFINDER_GMAIL_OAUTH_FILE": str(oauth),
        "JOBFINDER_X_BEARER_TOKEN": "secret_token",
        "JOBFINDER_INSTAGRAM_ACCESS_TOKEN": "secret_meta",
        "JOBFINDER_INSTAGRAM_USER_ID": "202099999",
        "JOBFINDER_TELEGRAM_INTAKE_TOKEN": "123:secret_telegram",
        "JOBFINDER_TELEGRAM_OWNER_ID": "101099999",
        "JF_WHATSAPP_ENABLED": "true", "JF_WHATSAPP_TOKEN": "secret-send",
        "JF_WHATSAPP_OWNER_NUMBER": "+919000000123", "JF_WHATSAPP_PHONE_NUMBER_ID": "1234567890",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "")
    reply = client.get("/api/sources/overview")
    data = reply.json()
    for key in ("gmail", "x", "instagram", "telegram"):
        assert data["intake"][key]["state"] == "configured"
    assert data["delivery"]["telegram"]["state"] == "needs_setup"
    assert data["delivery"]["whatsapp"]["state"] == "ready"
    for word in ("secret", "202099999", "101099999", "919000000123", "private-oauth"):
        assert word not in reply.text
    if os.name == "posix":
        oauth.chmod(0o644)
    else:
        oauth.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("JOBFINDER_TELEGRAM_OWNER_ID", "-1")
    monkeypatch.setenv("JOBFINDER_INSTAGRAM_USER_ID", "foo")
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", "bad token")
    data = client.get("/api/sources/overview").json()
    for key in ("gmail", "x", "instagram", "telegram"):
        assert data["intake"][key]["state"] == "needs_setup"


def test_board_union_excludes_queries_and_unconfigured_feeds(client, unconfigured_discovery, monkeypatch):
    monkeypatch.setattr(config, "HIMALAYAS_ENABLED", False)
    monkeypatch.setattr(config, "GREENHOUSE_BOARDS", ["alpha", "beta"])
    monkeypatch.setattr(board_registry, "load", lambda: {"greenhouse": ["alpha", "gamma"]})
    monkeypatch.setattr(config, "RSS_FEEDS", ["https://example.invalid/feed?secret=1"])
    response = client.get("/api/sources/overview")
    data = response.json()
    counts = {b["id"]: b["count"] for b in data["boards"]}
    assert counts["greenhouse"] == 3
    assert counts["lever"] == counts["himalayas"] == counts["careerjet"] == 0
    assert counts["unstop"] == counts["rss"] == 1
    assert data["board_count"] == 7  # Three ATS endpoints plus four direct company adapters.
    assert "secret" not in response.text


def test_last_full_scan_survives_partial_and_research_links_are_public(client):
    with store.session() as conn:
        workbench.prepare(conn)
        conn.executemany("""
            INSERT INTO workbench_runs(started,finished,scan_state,successful,failures,mail)
            VALUES('2026-12-01',?,?,?,?,'secret')""",
            [("2026-12-01","ok",2,0), ("2026-12-02","partial",1,1)])
        leads.add_signal(conn, kind="social", title="private", source="secret",
                         url="https://x.com/handle/status/123?access=secret")
        leads.add_signal(conn, kind="social", title="private",
                         url="https://example.invalid/private-path")
        leads.add_signal(conn, kind="social", title="done", url="https://x.com/test/status/789")
        conn.execute("UPDATE research_signals SET reviewed=1 WHERE title='done'")
    before = config.DB_PATH.read_bytes()
    reply = client.get("/api/sources/overview")
    data = reply.json()
    assert data["scan"]["latest"]["state"] == "partial"
    assert data["scan"]["last_success"]["finished"] == "2026-12-01"
    assert data["research"]["total"] == 3 and data["research"]["pending"] == 2
    assert [r["url"] for r in data["research"]["recent"]] == ["https://x.com/i/web/status/123"]
    assert "secret" not in reply.text and "private" not in reply.text
    assert config.DB_PATH.read_bytes() == before


def test_digest_uses_each_channels_selection_without_disclosing_job_data(client):
    now = datetime.now(timezone.utc)
    with store.session() as conn:
        for title, bucket, age in (("Software Engineer", "eligible", 1), ("Backend Engineer", "eligible", 30),
                                   ("ML Engineer", "needs_eyeball", 2)):
            stamp = (now - timedelta(hours=age)).isoformat(timespec="seconds")
            conn.execute("""INSERT INTO jobs(fingerprint,source,company,title,
                eligibility,assessed_at,first_seen,last_seen) VALUES(?, 'ashby', 'private', ?,?,?,?,?)""",
                         (title,title,bucket,stamp,stamp,stamp))
    before = config.DB_PATH.read_bytes()
    reply = client.get("/api/sources/digest")
    data = reply.json()
    assert data["preview_only"] and data["eligible"] == data["review"] == 1
    assert "New saved matches: 1" in data["whatsapp"]
    assert data["email"] == {"eligible": 1, "review": 1}
    assert data["telegram"] == {"eligible": 2, "review": 1}
    assert "private" not in reply.text and "Engineer" not in reply.text
    assert config.DB_PATH.read_bytes() == before


def test_corrupt_history_never_claims_a_quiet_day(client):
    config.DB_PATH.write_bytes(b"broken private database")
    overview = client.get("/api/sources/overview")
    assert overview.json()["history_unavailable"]
    digest = client.get("/api/sources/digest")
    assert digest.status_code == 503
    assert str(config.DB_PATH) not in digest.text
    assert config.DB_PATH.read_bytes() == b"broken private database"


def test_invalid_time_zone_never_creates_an_empty_preview(client, monkeypatch):
    monkeypatch.setenv("JF_OWNER_EMAIL", "test@example.org")
    monkeypatch.setenv("JF_SMTP_HOST", "smtp.example.org")
    monkeypatch.setenv("JF_SMTP_PASSWORD", "secret")
    monkeypatch.setenv("JF_SMTP_TLS", "implicit")
    monkeypatch.setenv("JF_SMTP_PORT", "465")
    before = client.get("/api/sources/overview").json()
    assert before["digest_timezone_valid"]
    assert before["delivery"]["email"]["state"] == "configured"
    monkeypatch.setenv("JF_DIGEST_TZ", "Invalid/private-zone")
    after = client.get("/api/sources/overview").json()
    assert not after["digest_timezone_valid"]
    assert after["delivery"]["email"]["state"] == "needs_setup"
    response = client.get("/api/sources/digest")
    assert response.status_code == 503
    assert "private-zone" not in response.text
    assert not config.DB_PATH.exists()
