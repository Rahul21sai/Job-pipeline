"""One applicant, one reviewed message. All send operations use a fixture."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from jobfinder import config, mail_digest, outreach, store
from tests.test_agent_screen import agent_workspace as agent_workspace
from tests.test_home_dashboard import chromium as chromium


ORIGIN = "http://127.0.0.1:8765"
HEADERS = {"X-RoleTrail": "local", "Origin": ORIGIN}
DRAFT = {"company": "Example", "role": "Backend Engineer", "recipient": "person@example.test",
         "subject": "Backend Engineer at Example", "body": "I built the example service. Could we discuss the role?"}
PREVIEW = "/api/outreach/email/preview"
SEND = "/api/outreach/email/send"


@pytest.fixture
def email_app(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "outreach.db")
    monkeypatch.setenv("JF_OUTREACH_SMTP_ENABLED", "true")
    monkeypatch.setattr(config, "is_owner_database", lambda path: path == config.DB_PATH)
    settings = mail_digest.Settings("smtp.example.test", 465, "implicit", "owner@example.test", "owner", "fictional")
    monkeypatch.setattr(mail_digest.Settings, "load", lambda: settings)
    app = FastAPI()
    app.include_router(outreach.router)
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 4567)) as client:
        yield client


def preview(client, **fields):
    result = client.post(PREVIEW, headers=HEADERS, json=DRAFT | fields)
    assert result.is_success, result.text
    return result.json()


def approval(client, **fields):
    reviewed = preview(client, **fields)
    return DRAFT | fields | {"ticket": reviewed["ticket"], "confirmed": True}


def test_preview_is_private_and_send_is_bound_to_review_and_account(email_app, monkeypatch):
    sent = []
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda account, msg, dest: sent.append((dest, msg)))
    client = email_app
    item = preview(client)
    assert item == preview(client)
    assert (item["recipient"], item["body"]) == (DRAFT["recipient"], DRAFT["body"])
    assert client.get("/api/outreach").json()["rows"][0]["state"] == "Drafted"
    approved = DRAFT | {"ticket": item["ticket"], "confirmed": True}
    assert client.post(SEND, headers=HEADERS, json=approved | {"confirmed": False}).status_code == 422
    for field in ("recipient", "subject", "body"):
        value = "other@example.test" if field == "recipient" else "Edited"
        assert client.post(SEND, headers=HEADERS, json=approved | {field: value}).status_code == 409
    assert not sent
    assert client.post(SEND, headers=HEADERS, json=approved).json()["status"] == "accepted"
    assert client.post(SEND, headers=HEADERS, json=approved).json()["status"] == "accepted"
    assert len(sent) == 1
    dest, msg = sent[0]
    assert str(msg["To"]) == dest == DRAFT["recipient"]
    assert str(msg["From"]) == "owner@example.test"
    assert str(msg["Message-ID"]) == email_app.get("/api/outreach").json()["latest_email_attempts"][str(item["log_id"])]["message_id"]
    assert msg.get_content().strip() == DRAFT["body"]
    assert client.post(PREVIEW, headers=HEADERS, json=DRAFT).status_code == 409
    public = client.get("/api/outreach").json()
    assert public["rows"][0]["state"] == "Sent by me"
    assert public["email_receipts"][str(item["log_id"])] == "accepted"
    with store.session() as conn:
        assert not conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        dump = "\n".join(conn.iterdump())
        assert DRAFT["recipient"] not in dump and DRAFT["body"] not in dump


@pytest.mark.parametrize("headers,fields,code", [
    ({"X-RoleTrail": "local", "Origin": "https://example.test"}, {}, 403),
    (HEADERS, {"recipient": "a@example.test,b@example.test"}, 422),
    (HEADERS, {"subject": "Hello\r\nCc: another@example.test"}, 422),
    (HEADERS, {"channel": "LinkedIn connection"}, 422),
])
def test_smtp_requires_single_reviewed_recipient_and_same_origin(email_app, headers, fields, code):
    assert email_app.post(PREVIEW, headers=headers, json=DRAFT | fields).status_code == code
    assert email_app.get("/api/outreach").json()["rows"] == []


def test_preview_and_send_both_respect_explicit_opt_in(email_app, monkeypatch):
    payload = approval(email_app)
    monkeypatch.delenv("JF_OUTREACH_SMTP_ENABLED")
    assert email_app.post(PREVIEW, headers=HEADERS, json=DRAFT).status_code == 409
    assert email_app.post(SEND, headers=HEADERS, json=payload).status_code == 409


def test_simultaneous_retries_and_uncertain_ack_do_not_resend(email_app, monkeypatch):
    started, finish, delivered = Event(), Event(), []
    def uncertain(*args):
        delivered.append(1)
        started.set()
        assert finish.wait(4)
        raise mail_digest.MailError("No DATA acknowledgement.")
    monkeypatch.setattr(mail_digest, "send_to_mailbox", uncertain)
    payload = approval(email_app)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(email_app.post, SEND, headers=HEADERS, json=payload)
        try:
            assert started.wait(4)
            assert email_app.post(SEND, headers=HEADERS, json=payload).status_code == 409
        finally:
            finish.set()
        assert future.result().json()["status"] == "uncertain"
    assert email_app.post(PREVIEW, headers=HEADERS, json=DRAFT).status_code == 409
    assert email_app.post(SEND, headers=HEADERS, json=payload).status_code == 409
    assert delivered == [1]
    report = email_app.get("/api/outreach").json()
    assert report["rows"][0]["state"] == "Drafted"
    attempt = next(iter(report["latest_email_attempts"].values()))
    assert attempt["status"] == "uncertain" and attempt["message_id"].endswith("@roletrail.local>")
    assert DRAFT["recipient"] not in str(attempt)


def test_smtp_refusal_requires_new_preview(email_app, monkeypatch):
    def refused(*args):
        raise mail_digest.DefinitelyUnsent("Refused.")
    monkeypatch.setattr(mail_digest, "send_to_mailbox", refused)
    old = approval(email_app)
    assert email_app.post(SEND, headers=HEADERS, json=old).json()["status"] == "refused"
    assert email_app.post(SEND, headers=HEADERS, json=old).status_code == 409
    new = approval(email_app)
    assert new["ticket"] != old["ticket"]
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda *args: None)
    assert email_app.post(SEND, headers=HEADERS, json=old).status_code == 409
    assert email_app.post(SEND, headers=HEADERS, json=new).json()["status"] == "accepted"


def test_native_handoffs_use_selected_job_and_reviewed_text(chromium, agent_workspace, monkeypatch):
    api = pytest.importorskip("playwright.sync_api")
    origin, posting = agent_workspace
    monkeypatch.setenv("JF_OUTREACH_SMTP_ENABLED", "false")
    with api.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 375, "height": 844})
            for channel in ("email", "linkedin"):
                page.goto(origin + "/outreach?" + urlencode({"channel": channel, "job": posting.fingerprint}))
                api.expect(page.locator("#company")).to_have_value(posting.company)
                api.expect(page.locator("#role")).to_have_value(posting.title)
                api.expect(page.locator("#link")).to_have_value(posting.url)
                page.locator("#proof").fill("I built the example queue.")
                page.locator("#build").click()
                if channel == "email":
                    page.locator("#recipient").fill(DRAFT["recipient"])
                    page.locator("#draft").fill("Subject: Role conversation\n\nReviewed body with a link & a question?")
                    api.expect(page.locator("#open-mail")).to_be_hidden()
                    page.locator("#message-reviewed").check()
                    href = urlsplit(page.locator("#open-mail").get_attribute("href"))
                    assert href.scheme == "mailto"
                    assert parse_qs(href.query) == {"subject": ["Role conversation"], "body": ["Reviewed body with a link & a question?"]}
                else:
                    search = urlsplit(page.locator("#search-people").get_attribute("href"))
                    assert search.hostname == "www.linkedin.com"
                    assert posting.company in parse_qs(search.query)["keywords"][0]
                    page.locator("#linkedin-profile").fill("https://example.test/in/person")
                    page.locator("#message-reviewed").check()
                    api.expect(page.locator("#open-person")).to_be_hidden()
                    page.locator("#linkedin-profile").fill("https://www.linkedin.com/in/example-person/")
                    page.locator("#message-reviewed").check()
                    api.expect(page.locator("#open-person")).to_have_attribute("href", "https://www.linkedin.com/in/example-person/")
                    assert page.evaluate("document.documentElement.scrollWidth") <= 375
        finally:
            browser.close()
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM outreach_log").fetchone()[0] == 0


def test_outreach_follows_an_imported_posting_through_alias_reconciliation(tmp_path, monkeypatch):
    from jobfinder import catalog
    from tests.test_vacancy_identity import JOB, direct, import_snapshot

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "aliases.db")
    import_snapshot(tmp_path)
    with store.session() as conn:
        imported, = catalog._rows(conn, JOB.company)
        selected = imported["catalog_id"]
        entry = outreach.record(conn, channel="LinkedIn connection", catalog_key=selected)
        assert conn.execute("SELECT job_id FROM outreach_log WHERE id=?", (entry,)).fetchone()[0] is None
        outreach.record(conn, channel="HR email", company=JOB.company, role=JOB.title)
    direct()
    with store.session() as conn:
        reconciled = catalog._lookup(conn, JOB.fingerprint)
        assert selected in reconciled["alias_ids"]
        assert [r["id"] for r in outreach.for_vacancy(conn, reconciled)] == [entry]
        assert [r["id"] for r in outreach.for_vacancy(conn, catalog._lookup(conn, selected))] == [entry]


def test_same_message_to_same_person_cannot_be_resent_under_different_job_context(email_app, monkeypatch):
    delivered = []
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda *args: delivered.append(1))
    first = approval(email_app)
    another = approval(email_app, role="Engineer", recipient="person@EXAMPLE.TEST")
    assert email_app.post(SEND, headers=HEADERS, json=first).json()["status"] == "accepted"
    assert email_app.post(SEND, headers=HEADERS, json=another).status_code == 409
    assert delivered == [1]


def test_owner_reviews_exact_smtp_preview_in_browser(chromium, agent_workspace, monkeypatch):
    api = pytest.importorskip("playwright.sync_api")
    origin, posting = agent_workspace
    monkeypatch.setenv("JF_OUTREACH_SMTP_ENABLED", "true")
    monkeypatch.setattr(config, "is_owner_database", lambda path: path == config.DB_PATH)
    settings = mail_digest.Settings("smtp.example.test", 465, "implicit", "owner@example.test", "owner", "fictional")
    monkeypatch.setattr(mail_digest.Settings, "load", lambda: settings)
    sent = []
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda sender, msg, dest: sent.append((dest, msg)))
    with api.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.goto(origin + "/outreach?" + urlencode({"channel": "email", "job": posting.fingerprint}))
            api.expect(page.locator("#company")).to_have_value(posting.company)
            page.locator("#proof").fill("I built the fixture queue.")
            page.locator("#recipient").fill(DRAFT["recipient"])
            page.locator("#build").click()
            page.locator("#message-reviewed").check()
            page.locator("#preview-email").click()
            api.expect(page.locator("#envelope")).to_contain_text(DRAFT["recipient"])
            assert not sent
            page.locator("#draft").fill("Subject: Reviewed example\n\nUpdated evidence for the role.")
            api.expect(page.locator("#send-email")).to_be_hidden()
            page.locator("#message-reviewed").check()
            page.locator("#preview-email").click()
            api.expect(page.locator("#delivery-text")).to_contain_text("Updated evidence")
            page.locator("#send-email").click()
            api.expect(page.locator("#message-status")).to_contain_text("SMTP accepted")
            api.expect(page.locator("#rows")).to_contain_text("Sent by me")
            api.expect(page.locator("#open-mail")).to_be_hidden()
            assert len(sent) == 1 and sent[0][0] == DRAFT["recipient"]
        finally:
            browser.close()


def test_same_email_cannot_act_on_another_explicit_draft(email_app, monkeypatch):
    with store.session() as conn:
        one, two = [outreach.record(conn, company=DRAFT["company"], role=DRAFT["role"], channel="HR email")
                    for _ in range(2)]
    sent = []
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda *args: sent.append(1))
    original = approval(email_app, log_id=one)
    assert email_app.post(PREVIEW, headers=HEADERS, json=DRAFT | {"log_id": two}).status_code == 409
    assert email_app.post(SEND, headers=HEADERS, json=original | {"log_id": two}).status_code == 409
    rows = email_app.get("/api/outreach").json()["rows"]
    assert [row["state"] for row in rows] == ["Drafted", "Drafted"] and not sent
    accepted = email_app.post(SEND, headers=HEADERS, json=original).json()
    assert accepted["log_id"] == one and accepted["status"] == "accepted"
    assert email_app.post(SEND, headers=HEADERS, json=original | {"log_id": two}).status_code == 409
    assert len(sent) == 1


def test_connections_csv_ranks_employer_matches_locally(chromium, agent_workspace):
    api = pytest.importorskip("playwright.sync_api")
    origin, posting = agent_workspace
    fixture = (
        '\ufeffNotes:\r\nYour export can include empty email addresses.\r\n\r\n'
        'First Name,Last Name,URL,Email Address,Company,Position,Connected On\r\n'
        'Audit,Able,,hidden@example.test,OtherCo,Engineering Manager,1 Jan 2025\r\n'
        'Pat,"Fox, Jr.",https://www.linkedin.com/in/pat-example/?tracking=drop,,Example Dynamics,Designer,2 Jan 2025\r\n'
        'Kai,"Lee ""K""",https://www.linkedin.com/in/kai-example/,,Example Dynamics,"Engineering Manager, Platform",2 Jan 2025\r\n'
        '<img src=x onerror=alert(7)>,Case,javascript:alert(1),,Example Dynamics,"UI\nDeveloper",3 Jan 2025\r\n'
        'Long,Name,,,Example Dynamics EU,Engineering Manager,4 Jan 2025\r\n'
    )
    with api.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 375, "height": 844})
            page.goto(origin + "/outreach?" + urlencode({"channel": "linkedin", "job": posting.fingerprint}))
            api.expect(page.locator("#company")).to_have_value(posting.company)
            requests = []
            page.on("request", lambda request: requests.append((request.method, request.url)))
            page.locator("#connections-file").set_input_files({"name": "Connections.csv", "mimeType": "text/csv",
                                                                "buffer": fixture.encode()})
            rows = page.locator("#connections-results li")
            api.expect(rows).to_have_count(3)
            api.expect(rows.first).to_contain_text('Kai Lee "K"')
            api.expect(page.locator("#connections-results")).to_contain_text("Pat Fox, Jr.")
            assert page.locator("#connections-results img").count() == 0
            unsafe = rows.filter(has_text="<img src=x")
            api.expect(unsafe).to_contain_text("UI")
            assert unsafe.get_by_role("link").count() == 0
            rows.first.get_by_role("button").click()
            api.expect(page.locator("#name")).to_have_value("Kai")
            api.expect(page.locator("#linkedin-profile")).to_have_value("https://www.linkedin.com/in/kai-example/")
            page.locator("#proof").fill("I built the example queue.")
            page.locator("#build").click()
            assert "Hi Kai," in page.locator("#draft").input_value()
            page.locator("#message-reviewed").check()
            api.expect(page.locator("#open-person")).to_have_attribute("href", "https://www.linkedin.com/in/kai-example/")
            page.locator("#connections-query").fill("Audit OtherCo")
            api.expect(rows).to_have_count(1)
            rows.first.get_by_role("button").click()
            api.expect(page.locator("#linkedin-profile")).to_have_value("")
            api.expect(page.locator("#message-reviewed")).not_to_be_checked()
            page.locator("#connections-clear").click()
            api.expect(rows).to_have_count(0)
            api.expect(page.locator("#connections-controls")).to_be_hidden()
            assert requests == []
        finally:
            browser.close()


def test_connections_csv_handles_missing_optional_columns_and_bad_inputs(chromium, agent_workspace):
    api = pytest.importorskip("playwright.sync_api")
    origin, posting = agent_workspace
    with api.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.goto(origin + "/outreach?" + urlencode({"channel": "linkedin", "job": posting.fingerprint}))
            api.expect(page.locator("#company")).to_have_value(posting.company)
            for content, expected in [
                (b"Company,Last Name,First Name\nExample Dynamics,Analyst,Sample", "1 match at Example Dynamics."),
                (b"First Name,Last Name,Company\nFoo,\"Missing", "unfinished quoted field"),
                (b"First,Last\nSam,Example", "First Name, Last Name and Company"),
                (b"a" * (5 * 1024 * 1024 + 1), "no larger than 5 MiB"),
            ]:
                page.locator("#connections-file").set_input_files({"name": "Connections.csv", "mimeType": "text/csv", "buffer": content})
                api.expect(page.locator("#connections-status")).to_contain_text(expected)
            assert page.locator("#connections-results li").count() == 0
        finally:
            browser.close()


def test_build_failure_keeps_reservation_available_and_alternate_workspace_cannot_send(email_app, monkeypatch):
    approved = approval(email_app)
    monkeypatch.setattr(config, "is_owner_database", lambda path: False)
    assert email_app.post(SEND, headers=HEADERS, json=approved).status_code == 409
    monkeypatch.setattr(config, "is_owner_database", lambda path: True)
    def cannot_build(self):
        raise ValueError("fixture serialization rejected")
    monkeypatch.setattr(outreach.EmailMessage, "as_bytes", cannot_build)
    assert email_app.post(SEND, headers=HEADERS, json=approved).status_code == 422
    overview = email_app.get("/api/outreach").json()
    assert overview["latest_email_attempts"] == {}
    assert list(overview["email_receipts"].values()) == ["ready"]
