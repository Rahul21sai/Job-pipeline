from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
import requests

from jobfinder import config, connections, store, tracker
from jobfinder.connection_providers import (
    IntegrationError, NOTION_FIELDS, NOTION_STAGES, NOTION_VERSION, OutcomeUnknown,
    RequestRejected, _posting, notion_properties,
)
from jobfinder.discover.base import JobPosting


SOURCE = "df083df5-35e9-496e-9084-192888f3a111"
POSTING = "https://example.org/jobs/234?jobId=234"
POSTING_WITH_SLASH = "https://example.org/jobs/234/?jobId=234"
NOW = datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status_code = status

    def json(self):
        return self.data


class FakeProvider:
    def __init__(self):
        self.calls = []
        self.pages = {}
        self.next_response = None
        self.query = None
        self.create_with_timeout = False
        self.properties = {
            name: {"type": kind} for name, kind in NOTION_FIELDS.items()
        }
        self.properties["Stage"]["select"] = {
            "options": [{"name": stage} for stage in (*NOTION_STAGES, "Review")],
        }

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def seed(self, *, stage="Review", posting=POSTING):
        page_id = str(uuid4())
        self.pages[page_id] = {
            "object": "page", "id": page_id, "archived": False,
            "parent": {"type": "data_source_id", "data_source_id": SOURCE},
            "properties": notion_properties({
                "Role": "Seeded role", "Company": "Example", "RoleTrail ID": "", "Stage": stage,
                "Posting": posting, "Applied": None, "Follow-up": None,
            }),
        }
        return page_id

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.next_response is not None:
            result, self.next_response = self.next_response, None
            if isinstance(result, Exception):
                raise result
            return result
        if "graph.facebook.com" in url:
            return FakeResponse({"messages": [{"id": "wamid.synthetic"}]})
        if url.endswith("/query"):
            if self.query is not None:
                return FakeResponse(self.query(kwargs))
            return FakeResponse({"results": list(self.pages.values()), "has_more": False})
        if method == "GET" and "/data_sources/" in url:
            return FakeResponse({"properties": self.properties})
        if method == "POST":
            page_id = self.seed()
            self.pages[page_id]["properties"] = kwargs["json"]["properties"].copy()
            if self.create_with_timeout:
                raise requests.ReadTimeout("private remote data")
            return FakeResponse(self.pages[page_id])
        page = self.pages[url.rsplit("/", 1)[1]]
        if method == "PATCH":
            page["properties"].update(kwargs["json"]["properties"])
        return FakeResponse(page)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "jobs.db"
    with tracker.session(db_path=path, write=True) as conn:
        app = tracker.add_external(
            conn, "Local company", "Software engineer",
            "https://example.org/jobs/234/?utm_medium=foo&jobId=234&access_token=private-query",
        )
        conn.execute("UPDATE tracker_details SET receipt='private-receipt', filename='private.pdf' WHERE app=?", (app,))
    return path, app


@pytest.fixture
def provider(monkeypatch):
    instance = FakeProvider()
    for name, value in {
        "JF_NOTION_ENABLED": "true",
        "JF_NOTION_DATA_SOURCE_ID": SOURCE,
        "JF_NOTION_TOKEN": "private-notion-token",
        "JF_WHATSAPP_ENABLED": "true",
        "JF_WHATSAPP_TOKEN": "private-meta-token",
        "JF_WHATSAPP_OWNER_NUMBER": "+919000000123",
        "JF_WHATSAPP_PHONE_NUMBER_ID": "1234567890",
        "JF_DIGEST_TZ": "UTC",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(connections, "private_http", lambda: instance)
    monkeypatch.setattr("jobfinder.connection_providers.time.sleep", lambda _: None)
    return instance


def test_preview_is_offline_and_only_reads_the_allowed_projection(db, tmp_path, capsys, provider):
    path, _ = db
    before = path.read_bytes()
    assert connections.main(["--db", str(path)]) == 0
    output = capsys.readouterr().out
    assert "Software engineer" in output and POSTING_WITH_SLASH in output and "WhatsApp preview" in output
    assert "access_token" not in output and "private-receipt" not in output and "private.pdf" not in output
    assert not provider.calls
    assert path.read_bytes() == before
    missing = tmp_path / "missing.db"
    assert "No local RoleTrail database yet" in connections.preview(missing)
    assert not missing.exists()


def test_notion_creates_once_and_updates_only_allowed_properties(db, provider):
    path, app = db
    assert connections.sync_notion(path)["created"] == 1
    assert len(provider.pages) == 1
    create_calls = [call for call in provider.calls if call[1].endswith("/pages")]
    assert len(create_calls) == 1
    action, _, options = create_calls[0]
    assert action == "POST"
    assert options["headers"] == {
        "Authorization": "Bearer private-notion-token", "Notion-Version": NOTION_VERSION,
    }
    assert options["allow_redirects"] is False
    assert options["json"]["parent"] == {"type": "data_source_id", "data_source_id": SOURCE}
    assert set(options["json"]["properties"]) == set(NOTION_FIELDS)
    assert options["json"]["properties"]["Posting"] == {"url": POSTING_WITH_SLASH}
    assert connections.sync_notion(path)["unchanged"] == 1
    with store.session(path) as conn:
        conn.execute("UPDATE applications SET outcome='applied' WHERE id=?", (app,))
    assert connections.sync_notion(path)["updated"] == 1
    assert len(provider.pages) == 1
    page = next(iter(provider.pages.values()))
    page["properties"]["Stage"] = {"select": {"name": "Interview"}}
    assert connections.sync_notion(path)["protected"] == 1
    assert page["properties"]["Stage"]["select"]["name"] == "Interview"


def test_notion_preserves_the_public_indeed_posting_id(db, provider):
    path, app = db
    with tracker.session(db_path=path, write=True) as conn:
        conn.execute(
            "UPDATE tracker_details SET posting=? WHERE app=?",
            ("https://in.indeed.com/viewjob?jk=01AB456789abcdef&from=mail&token=private", app),
        )
    assert connections.sync_notion(path)["created"] == 1
    page = next(iter(provider.pages.values()))
    assert page["properties"]["Posting"] == {"url": "https://in.indeed.com/viewjob?jk=01AB456789abcdef"}


@pytest.mark.parametrize("url", [
    "https://www.example.org/viewjob?jk=0123456789abcdef",
    "https://indeed.com.example.org/viewjob?jk=0123456789abcdef",
    "https://www.indeed.com/rc/clk?jk=0123456789abcdef",
    "https://www.indeed.com/viewjob?jk=0123456789abcdeg",
    "https://www.indeed.com/viewjob?jk=0123456789abcdef&jk=",
])
def test_notion_omits_jk_outside_a_single_indeed_posting_id(url):
    assert _posting(url) == url.split("?", 1)[0]


def test_notion_adopts_single_seed_and_preserves_manual_stages(db, provider):
    path, app = db
    with tracker.session(db_path=path, write=True) as conn:
        conn.execute("UPDATE tracker_details SET posting=? WHERE app=?", (POSTING + "&utm_source=site", app))
        tracker.add_external(conn, "Other company", "Analyst", "https://example.com/jobs/another")
    page_id = provider.seed(posting="https://EXAMPLE.ORG/jobs/234/?jobId=234")
    other_id = provider.seed(stage="Interview", posting="https://example.com/jobs/another/")
    assert connections.sync_notion(path) == {
        "created": 0, "updated": 0, "adopted": 1, "unchanged": 0, "protected": 1,
    }
    assert set(provider.pages) == {page_id, other_id}
    assert provider.pages[page_id]["properties"]["RoleTrail ID"]["rich_text"]
    assert provider.pages[other_id]["properties"]["RoleTrail ID"]["rich_text"] == []
    assert provider.pages[other_id]["properties"]["Stage"]["select"]["name"] == "Interview"


def test_notion_protects_ambiguous_seeds(db, provider):
    path, app = db
    with tracker.session(db_path=path, write=True) as conn:
        conn.execute("UPDATE tracker_details SET posting=? WHERE app=?", (POSTING, app))
    one = provider.seed()
    two = provider.seed()
    assert connections.sync_notion(path)["protected"] == 1
    assert set(provider.pages) == {one, two}
    assert all(method != "PATCH" for method, _, _ in provider.calls)


def test_notion_reconciles_ambiguous_create_and_protects_missing_link(db, provider):
    path, _ = db
    provider.create_with_timeout = True
    with pytest.raises(OutcomeUnknown, match="Notion did not acknowledge"):
        connections.sync_notion(path)
    assert len(provider.pages) == 1
    assert connections.sync_notion(path)["unchanged"] == 1
    provider.pages.clear()
    with pytest.raises(IntegrationError, match="previously linked or pending"):
        connections.sync_notion(path)
    assert len([url for _, url, _ in provider.calls if url.endswith("/pages")]) == 1


def test_notion_stops_before_writes_on_incomplete_or_duplicate_pagination(db, provider):
    def incomplete(kwargs):
        names = {name for kind, name in kwargs["params"] if kind == "filter_properties"}
        assert names == set(NOTION_FIELDS)
        return {"request_status": {"type": "incomplete"}, "results": [], "has_more": False}

    provider.query = incomplete
    with pytest.raises(IntegrationError, match="incomplete set"):
        connections.sync_notion(db[0])
    assert not [url for _, url, _ in provider.calls if url.endswith("/pages")]
    provider.query = lambda kwargs: {"results": [], "has_more": True, "next_cursor": "same"}
    with pytest.raises(IntegrationError, match="invalid pagination"):
        connections.sync_notion(db[0])


def test_check_notion_checks_schema_even_when_sync_is_off(db, provider, monkeypatch, capsys):
    monkeypatch.setattr(config, "DB_PATH", db[0])
    monkeypatch.setenv("JF_NOTION_ENABLED", "false")
    assert connections.main(["--db", str(db[0]), "--check-notion"]) == 0
    assert len(provider.calls) == 1 and provider.calls[0][0] == "GET"
    assert connections.main(["--db", str(db[0]), "--sync-notion"]) == 1
    assert "opt in" in capsys.readouterr().err
    assert connections.connection_status(db[0])["notion"]["state"] == "off"


@pytest.mark.parametrize("mode", ["--sync-notion", "--send-whatsapp"])
def test_connection_cli_sends_only_the_checkout_database(mode, db, provider, monkeypatch, capsys):
    path, _ = db
    checkout_db = path.with_name("checkout.db")
    monkeypatch.setattr(config, "DB_PATH", checkout_db)
    before = path.read_bytes()
    assert connections.main(["--db", str(path), mode]) == 1
    assert "require this checkout's database" in capsys.readouterr().err
    assert not provider.calls
    assert path.read_bytes() == before
    assert list(path.parent.iterdir()) == [path]

    path.rename(checkout_db)
    assert connections.main(["--db", str(checkout_db), mode]) == 0
    assert provider.calls


def _assessments(path, app):
    with store.session(path) as conn:
        for number, bucket, when in (
            (1, "eligible", "2026-12-09T02:01:00+00:00"),
            (2, "needs_eyeball", "2026-12-09T02:58:00+00:00"),
            (3, "eligible", "2026-12-07T02:01:00+00:00"),
            (4, "needs_eyeball", "2026-12-09T08:59:00+00:00"),
        ):
            job, _ = store.upsert_job(
                conn, JobPosting("manual", f"Company {number}", f"Role {number}", url=f"https://example.com/{number}"),
            )
            conn.execute("UPDATE jobs SET eligibility=?, assessed_at=? WHERE id=?", (bucket, when, job))
        conn.execute("UPDATE tracker_details SET follow_up='2026-12-09' WHERE app=?", (app,))


def test_whatsapp_uses_owner_and_meaningful_template_then_deduplicates(db, provider):
    path, app = db
    _assessments(path, app)
    assert "New saved matches: 1. Saved jobs to review: 1. Follow-ups due: 1." in connections.preview(
        path, notion=False, now=NOW,
    )
    assert "accepted the digest" in connections.send_digest(path, now=NOW)
    assert "already accepted" in connections.send_digest(path, now=NOW)
    assert len(provider.calls) == 1
    method, url, request = provider.calls[0]
    assert method == "POST" and url == "https://graph.facebook.com/v27.0/1234567890/messages"
    assert request["json"]["to"] == "919000000123"
    assert request["headers"] == {"Authorization": "Bearer private-meta-token"}
    template = request["json"]["template"]
    assert template["name"] == "roletrail_owner_digest" and template["language"]["code"] == "en_US"
    assert template["components"] == [{"type": "body", "parameters": [
        {"type": "text", "text": value} for value in ("2026-12-09", "1", "1", "1")
    ]}]


def test_whatsapp_distinguishes_rejection_and_uncertain_acceptance(db, provider):
    path, _ = db
    provider.next_response = FakeResponse({"error": "unsafe private details"}, 403)
    with pytest.raises(RequestRejected, match="rejected authorization") as rejected:
        connections.send_digest(path, now=NOW)
    assert "unsafe private details" not in str(rejected.value)
    provider.next_response = requests.ReadTimeout("sensitive underlying message")
    with pytest.raises(OutcomeUnknown, match="did not acknowledge"):
        connections.send_digest(path, now=NOW)
    with pytest.raises(IntegrationError, match="2026-12-09 is unresolved"):
        connections.send_digest(path, now=NOW)
    assert len(provider.calls) == 2
    connections.resolve_whatsapp(path, "2026-12-09", accepted=False)
    assert "accepted the digest" in connections.send_digest(path, now=NOW)
    assert len(provider.calls) == 3


def test_connections_api_and_page_omit_private_values(db, provider, monkeypatch):
    path, _ = db
    monkeypatch.setattr(config, "DB_PATH", Path(path))
    connections.sync_notion(path)
    connections.send_digest(path, now=NOW)
    calls = provider.calls[:]
    app = FastAPI()
    app.include_router(connections.router)
    with TestClient(app) as test:
        response = test.get("/api/connections")
        page = test.get("/connections")
        assert test.post("/api/connections").status_code == 405
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["notion"]["last_run"]["state"] == "completed"
    assert response.json()["whatsapp"]["last_run"] == {"day": "2026-12-09", "state": "accepted"}
    assert page.status_code == 200 and "Connections · RoleTrail" in page.text
    assert "--preview-notion" in page.text and "{whatsapp_history}" not in page.text
    for value in (SOURCE, "private-notion-token", "private-meta-token", "919000000123", "Software engineer", "wamid"):
        assert value not in response.text + page.text
    assert provider.calls == calls


def test_legacy_tracker_is_read_only(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE applications (id INTEGER, job_id INTEGER, company TEXT, role TEXT, outcome TEXT);
            INSERT INTO applications VALUES (8,NULL,'Example','Legacy role','prepared');
        """)
    assert "Legacy role" in connections.preview(path, now=NOW)
    with sqlite3.connect(path) as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(applications)")]
    assert "applied_at" not in columns
