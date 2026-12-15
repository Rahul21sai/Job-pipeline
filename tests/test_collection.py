"""Offline regression checks for the scheduled worker, cursor commits and lease recovery."""

import sqlite3
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from jobfinder import collection, config, connections, leads, workbench
from jobfinder import inbox_sources as api

LINK = api.Signal("LinkedIn", "https://www.linkedin.com/jobs/view/123456/", "other")


def setup_source(path, source="telegram", value="", now=100, **options):
    collection.configure(source, True, 15, value, path=path, now=now, **options)


def tick(path, instant, fn):
    return collection.run_due(path=path, clock=lambda: instant, collector=fn)


def test_idle_does_not_create_db(tmp_path):
    path = tmp_path / "missing" / "data.db"
    assert tick(path, 100, None) == {}
    assert not any(row["enabled"] for row in collection.status(path)["schedules"])
    assert not path.parent.exists()


def test_idempotent_collection_pause_and_durable_cursor(tmp_path):
    path = tmp_path / "job.db"
    setup_source(path)
    cursors = []

    def source(name, value, cursor):
        cursors.append(cursor)
        return collection.Batch(signals=(LINK,), cursor="43", received=1)

    assert tick(path, 100, source) == {"telegram": "ok"}
    setup_source(path, now=110)  # saving unchanged settings does not force a request
    assert tick(path, 999, source) == {}
    assert tick(path, 1000, source) == {"telegram": "ok"}
    collection.configure("telegram", False, 15, path=path, now=1001)
    assert tick(path, 2000, source) == {}
    setup_source(path, now=2001)
    assert tick(path, 2001, source) == {"telegram": "ok"}
    assert cursors == ["", "43", "43"]
    assert [r["added"] for r in collection.status(path)["runs"]] == [0, 0, 1]
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT url FROM research_signals").fetchall() == [(LINK.url,)]


def test_two_workers_and_crash_recovery(tmp_path):
    path, entered, release = tmp_path / "data.db", Event(), Event()
    setup_source(path)

    def slow(*args):
        entered.set()
        assert release.wait(5)
        return collection.Batch()

    outcomes = {}
    thread = Thread(target=lambda: outcomes.update(tick(path, 100, slow)))
    thread.start()
    try:
        assert entered.wait(5)
        assert tick(path, 200000, lambda *_: pytest.fail("overlapping collection")) == {}
    finally:
        release.set()
        thread.join(5)
    assert outcomes == {"telegram": "ok"}
    # Interrupted after claim. Closing the sidecar handle simulates OS process exit.
    with connections._run_lock(path, "collect-telegram"):
        assert collection._claim(path, "telegram", 2000)
    assert tick(path, 2001, lambda *_: collection.Batch()) == {"telegram": "ok"}
    assert [r["state"] for r in collection.status(path)["runs"]] == ["ok", "interrupted", "ok"]


def test_roll_back_links_and_cursor_on_failure(tmp_path, monkeypatch):
    path = tmp_path / "data.db"
    setup_source(path)
    other = api.Signal("LinkedIn", "https://www.linkedin.com/jobs/view/987654/", "other")
    original = leads.add_signal

    def write(conn, **data):
        if data["url"] == other.url:
            raise OSError("secret-page-and-contact")
        return original(conn, **data)

    monkeypatch.setattr(leads, "add_signal", write)
    batch = collection.Batch(signals=(LINK, other), cursor="101", received=2)
    assert tick(path, 100, lambda *_: batch) == {"telegram": "failed"}
    assert tick(path, 399, lambda *_: batch) == {}
    observed = []

    def retry(name, value, cursor):
        observed.append(cursor)
        return batch

    monkeypatch.setattr(leads, "add_signal", original)
    assert tick(path, 400, retry) == {"telegram": "ok"}
    assert observed == [""]
    assert [r["added"] for r in collection.status(path)["runs"]] == [2, 0]
    assert "secret-page" not in path.read_bytes().decode(errors="replace")


def test_changing_scope_in_flight_discards_stale_private_leads(tmp_path, offline_x_search):
    path = tmp_path / "job.db"
    setup_source(path, "x", "backend")

    def collect(name, query, cursor):
        setup_source(path, "x", "data", now=130)
        return collection.Batch(signals=(LINK,), received=1)

    assert tick(path, 120, collect) == {"x": "reconfigured"}
    assert collection.status(path)["runs"][0]["added"] == 0
    assert tick(path, 130, lambda *_: collection.Batch()) == {"x": "ok"}


def test_one_source_failure_never_stops_others_and_backoff_is_bounded(tmp_path, offline_x_search):
    path = tmp_path / "job.db"
    setup_source(path, "x", "software")
    setup_source(path, "instagram", "hiring")

    def collect(name, *_):
        if name == "instagram":
            raise ValueError("private-message")
        return collection.Batch()

    assert tick(path, 100, collect) == {"instagram": "failed", "x": "ok"}
    for when in (400, 1000, 1900, 2800):
        assert tick(path, when, collect)["instagram"] == "failed"
    assert tick(path, 3699, collect) == {}
    assert "private-message" not in str(collection.status(path))


def test_bounded_telegram_owner_scope_and_offset(monkeypatch):
    monkeypatch.setenv("JOBFINDER_TELEGRAM_INTAKE_TOKEN", "123456:fictional_bot_token")
    monkeypatch.setenv("JOBFINDER_TELEGRAM_OWNER_ID", "123")

    def update(update_id, sender, url):
        return {
            "update_id": update_id,
            "message": {
                "chat": {"id": sender, "type": "private"},
                "from": {"id": sender, "is_bot": False},
                "text": url,
            },
        }

    def request(provider, method, url, *, params):
        assert method == "GET" and url.endswith("/getUpdates")
        assert params == {"limit": 100, "timeout": 0, "offset": "44"}
        return {
            "ok": True,
            "result": [
                update(44, 99, "https://x.com/i/web/status/7654321"),
                update(45, 123, LINK.url),
            ],
        }

    monkeypatch.setattr(api, "request", request)
    batch = collection.collect("telegram", "", "44")
    assert batch.signals == (LINK,)
    assert batch.cursor == "46"


def test_gmail_uses_scoped_pagination_and_discards_message(monkeypatch):
    import base64

    monkeypatch.setattr(api, "google_access_token", lambda *_: "fictional")

    def request(provider, method, url, *, params, headers):
        assert method == "GET"
        if url.endswith("/labels"):
            return {"labels": [{"name": "Alerts", "type": "user", "id": "Label_99"}]}
        if url.endswith("/messages"):
            assert params["maxResults"] == 10 and params["pageToken"] == "page2"
            assert params["labelIds"] == "Label_99"
            return {"messages": [{"id": "abc123"}], "nextPageToken": "page3"}
        raw = f"Subject: private\r\n\r\n{LINK.url}\r\n".encode()
        return {"raw": base64.urlsafe_b64encode(raw).decode(), "labelIds": ["Label_99"]}

    monkeypatch.setattr(api, "request", request)
    batch = collection.collect("gmail", "Alerts", "page2")
    assert batch.signals == (LINK,) and batch.cursor == "page3" and "private" not in str(batch)


def test_board_partial_and_shared_reservation(tmp_path, monkeypatch):
    import jf

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobfinder.db")

    def sweep(profile, **kwargs):
        assert callable(kwargs.pop("source_runner"))
        assert kwargs == {"classify": False, "fetch_jds": False, "verbose": False,
                          "write_batch_size": 250}
        return SimpleNamespace(
            notes=["A: 1 posting(s)", "B failed: timeout"], postings=[1], new_count=1
        )

    monkeypatch.setattr(jf, "_sweep", sweep)
    monkeypatch.setattr("jobfinder.profile.load_profile", lambda: object())
    assert collection.collect("boards", "", "").state == "partial"
    assert workbench.reserve_scan()
    assert collection.collect("boards", "", "").state == "busy"


@pytest.mark.parametrize(
    "source,interval,value",
    [
        ("gmail", 0, "label"),
        ("gmail", 15, ""),
        ("x", 15, "a\nb"),
        ("instagram", 20, "two tags"),
        ("gmail", 10081, "label"),
        ("boards", 15, "https://example.org"),
        ("linkedin", 30, ""),
    ],
)
def test_invalid_scopes_do_not_write(tmp_path, source, interval, value):
    path = tmp_path / "not-yet.db"
    with pytest.raises(ValueError):
        collection.configure(source, True, interval, value, path=path)
    assert not path.exists()


def test_gmail_expired_cursor_restarts_in_custom_label_only(monkeypatch):
    monkeypatch.setattr(api, "google_access_token", lambda *_: "fictional")
    seen = []

    def request(provider, method, url, *, params, headers):
        if url.endswith("/labels"):
            return {"labels": [{"name": "Alerts", "type": "user", "id": "Label_42"}]}
        assert url.endswith("/messages") and params["labelIds"] == "Label_42"
        seen.append(params.get("pageToken"))
        if "pageToken" in params:
            raise api.InboxProblem("Gmail returned HTTP 400. Check access and quota.")
        return {"messages": []}

    monkeypatch.setattr(api, "request", request)
    assert collection.collect("gmail", "Alerts", "expired").cursor == ""
    assert seen == ["expired", None]


def test_external_database_cannot_borrow_owner_credentials(tmp_path):
    path = tmp_path / "foreign.db"
    setup_source(path, "gmail", "Alerts")
    with pytest.raises(ValueError, match="owner database"):
        collection.run_due(path=path)


def test_partial_x_response_keeps_valid_links_and_retries(tmp_path, monkeypatch, offline_x_search):
    from jobfinder import connector_vault

    monkeypatch.setattr(connector_vault, "directory", lambda: tmp_path / "credentials")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data.db")
    setup_source(config.DB_PATH, "x", "sde")
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", "fake_test_token")
    data = {"errors": [{"detail": "private"}], "data": [{"id": "1234567", "text": LINK.url}]}
    monkeypatch.setattr(api, "request", lambda *_args, **_kwargs: data)
    assert collection.run_due(clock=lambda: 100) == {"x": "partial"}
    del data["data"]
    assert collection.run_due(clock=lambda: 400) == {"x": "failed"}
    runs = collection.status()["runs"]
    assert [(r["state"], r["added"]) for r in runs] == [("failed", 0), ("partial", 2)]
    assert "private" not in str(runs)


@pytest.mark.parametrize("source", ["telegram", "gmail"])
def test_account_bound_pagination_rotation_and_inflight_discard(tmp_path, monkeypatch, source):
    import base64
    from jobfinder import connector_vault as vault

    db = tmp_path / "data.db"
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(vault, "directory", lambda: tmp_path / "secrets")
    token_key, owner_key = vault.KEYS["telegram"]

    def account(letter):
        number = 123 if letter == "a" else 456
        if source == "telegram":
            return {token_key: f"{number}:fictional_bot_{letter}", owner_key: str(number)}
        return dict(
            client_id="exampleclient",
            client_secret="fictionalsecret",
            refresh_token=f"refresh-{letter}",
        )

    vault.replace(source, account("a"))
    setup_source(db, source, "Jobs" if source == "gmail" else "")
    reads = []

    def request(provider, method, url, **kwargs):
        if url == api.GOOGLE_OAUTH:
            letter = kwargs["data"]["refresh_token"][-1]
            return {
                "access_token": f"fictional-{letter}",
                "scope": api.GMAIL_SCOPE,
                "token_type": "Bearer",
            }
        params = kwargs["params"]
        if source == "gmail":
            letter = kwargs["headers"]["Authorization"][-1]
            if url.endswith("/labels"):
                return {"labels": [{"type": "user", "name": "Jobs", "id": "Label_1"}]}
            if url.endswith("/messages"):
                reads.append((letter, params.get("pageToken")))
                return {"messages": [{"id": "msg"}], "nextPageToken": "next-" + letter}
            link = f"https://www.linkedin.com/jobs/view/{200000 + len(reads)}/"
            raw = base64.urlsafe_b64encode(f"Subject: fictional\r\n\r\n{link}".encode()).decode()
            response = {"labelIds": ["Label_1"], "raw": raw}
        else:
            letter = "a" if "bot123:" in url else "b"
            reads.append((letter, params.get("offset")))
            owner = 123 if letter == "a" else 456
            link = f"https://www.linkedin.com/jobs/view/{200000 + len(reads)}/"
            response = {
                "ok": True,
                "result": [
                    {
                        "update_id": 100 if letter == "a" else 5,
                        "message": {
                            "chat": {"type": "private", "id": owner},
                            "from": {"id": owner, "is_bot": False},
                            "text": link,
                        },
                    }
                ],
            }
        if len(reads) == 4:
            vault.replace(source, account("a"))
        return response

    monkeypatch.setattr(api, "request", request)
    for when in (100, 1000):
        assert collection.run_due(clock=lambda: when) == {source: "ok"}
    vault.replace(source, account("b"))
    assert collection.run_due(clock=lambda: 1900) == {source: "ok"}
    assert collection.run_due(clock=lambda: 2800) == {source: "reconfigured"}
    assert collection.run_due(clock=lambda: 2801) == {source: "ok"}
    a_cursor, b_cursor = ("101", "6") if source == "telegram" else ("next-a", "next-b")
    assert reads == [("a", None), ("a", a_cursor), ("b", None), ("b", b_cursor), ("a", None)]
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM research_signals").fetchone()[0] == 4
        assert not conn.execute(
            "SELECT 1 FROM research_signals WHERE url LIKE '%200004/%'"
        ).fetchone()
    for rows in (collection.status(db), db.read_bytes()):
        assert "fictional_bot_" not in str(rows) and "refresh-a" not in str(rows)


def test_gmail_credential_file_replacement_and_legacy_unbound_cursor(tmp_path, monkeypatch):
    import json
    from jobfinder import connector_vault as vault

    db, grant = tmp_path / "data.db", tmp_path / "grant.json"
    monkeypatch.setattr(vault, "directory", lambda: tmp_path / "secrets")
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setenv("JOBFINDER_GMAIL_OAUTH_FILE", str(grant))

    def replace_grant(letter):
        grant.write_text(
            json.dumps(
                {
                    "client_id": "exampleclient",
                    "client_secret": "examplesecret",
                    "refresh_token": "refresh-" + letter,
                }
            ),
            encoding="utf-8",
        )
        grant.chmod(0o600)

    replace_grant("a")
    setup_source(db, "gmail", "Jobs")
    with sqlite3.connect(db) as conn:
        conn.execute("ALTER TABLE collection_schedules DROP COLUMN cursor_owner")
        conn.execute("UPDATE collection_schedules SET cursor='legacy-token'")
    reads = []
    real_access_token = api.google_access_token

    def rotate_file(http, variable, scope):
        if not reads:
            replace_grant("b")
        return real_access_token(http, variable, scope)

    monkeypatch.setattr(api, "google_access_token", rotate_file)

    def request(provider, method, url, **kwargs):
        if url == api.GOOGLE_OAUTH:
            letter = kwargs["data"]["refresh_token"][-1]
            return {
                "access_token": "fictional-" + letter,
                "scope": api.GMAIL_SCOPE,
                "token_type": "Bearer",
            }
        if url.endswith("/labels"):
            return {"labels": [{"type": "user", "name": "Jobs", "id": "Label_1"}]}
        reads.append((kwargs["headers"]["Authorization"][-1], kwargs["params"].get("pageToken")))
        return {"messages": [], "nextPageToken": "pageB"}

    monkeypatch.setattr(api, "request", request)
    assert collection.run_due(clock=lambda: 100) == {"gmail": "reconfigured"}
    assert collection.run_due(clock=lambda: 101) == {"gmail": "ok"}
    assert collection.run_due(clock=lambda: 1001) == {"gmail": "ok"}
    assert reads == [("a", None), ("b", None), ("b", "pageB")]
