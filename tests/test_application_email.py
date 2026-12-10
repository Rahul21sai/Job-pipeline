"""One employer-advertised email application, with a simulated SMTP provider."""
import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
import pytest

from jobfinder import application_email as delivery
from jobfinder import config, mail_digest, store, tracker
from jobfinder.discover.base import JobPosting
from jobfinder.web import app

ROOT = "/api/application-email"
ORIGIN = {"Origin": "http://localhost", "X-RoleTrail": "local"}
POSTING = "https://boards.greenhouse.io/synthetic/jobs/456"
MASTER = "Zoë Example\nzoe@example.test\n- Built Python APIs."
INVITE = "To apply, email your résumé to hiring@example.test."


@pytest.fixture()
def vacancy(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ledger.db")
    monkeypatch.setattr(config, "is_owner_database", lambda path: path == config.DB_PATH)
    monkeypatch.setenv("JF_APPLICATION_SMTP_ENABLED", "true")
    monkeypatch.setattr(mail_digest.Settings, "load", lambda: mail_digest.Settings(
        "smtp.example.test", 465, "implicit", "applicant@example.test", "synthetic", "fixture"))
    role = JobPosting("greenhouse:synthetic", "Synthetic Co", "Backend Engineer", "Bengaluru", POSTING,
                      description="Build services in Python. " + INVITE, board_posting_id="456")
    with store.session() as conn:
        store.upsert_job(conn, role)
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 45000))
    request = {"job": role.fingerprint, "master": MASTER, "jd": "Build services in Python."}
    version = client.post("/api/resume/versions", headers=ORIGIN, json=request).json()["id"]
    client.post(f"/api/resume/versions/{version}/approve", headers=ORIGIN, json={"reviewed": True}).raise_for_status()
    return client, role, version


def preview(client, role):
    return client.post(ROOT + "/preview", headers=ORIGIN, json={"job": role.fingerprint})


def send(client, role, packet, **overrides):
    return client.post(ROOT + "/send", headers=ORIGIN, json={
        "job": role.fingerprint, "preview_id": packet["preview_id"], "confirmed": True, **overrides})


def test_accepted_marks_only_one_application_with_exact_attachment(vacancy, monkeypatch):
    client, role, version = vacancy
    assert 'id="email-application"' in client.get("/autofill", params={"job": role.fingerprint}).text
    packet = preview(client, role).json()
    assert packet["recipient"] == "hiring@example.test" and packet["instruction"] == INVITE
    assert packet["sender"] == "applicant@example.test"
    assert packet["version"] == version
    captured = []
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda s, msg, to: captured.append((msg, to)))
    assert send(client, role, packet, confirmed=False).status_code == 422
    assert send(client, role, packet, preview_id="f"*64).status_code == 409
    result = send(client, role, packet)
    assert result.status_code == 200, result.text
    receipt = result.json()
    assert receipt["status"] == "accepted" and send(client, role, packet).json() == receipt
    assert len(captured) == 1
    message, mailbox = captured[0]
    assert mailbox == message["To"] == packet["recipient"]
    assert message["Subject"] == packet["subject"] and message["From"] == packet["sender"]
    assert message.get_body().get_content().rstrip("\n") == packet["body"]
    pdf = next(message.iter_attachments()).get_payload(decode=True)
    assert hashlib.sha256(pdf).hexdigest() == packet["sha"]
    assert client.get(f"/api/tracker/{receipt['app']}/resume").content == pdf
    with tracker.session() as conn:
        application = tracker.row(conn, receipt["app"])
        assert application["applied_at"] and application["channel"] == "email_application"
        assert not application["first_response_at"] and "SMTP accepted" in application["receipt"]
    assert 'id="email-receipt"' in client.get("/autofill", params={"job": role.fingerprint}).text


@pytest.mark.parametrize("text", [
    "Questions? Contact hiring@example.test.",
    "Do not send your résumé to hiring@example.test.",
    "Send your résumé to one@example.test. Send your résumé to two@example.test.",
    "Send your résumé to primary@example.test or secondary@example.test.",
    INVITE + " Include a cover letter.",
    INVITE + " Use the subject line REF-45.",
    INVITE + " Attach a writing sample.",
    INVITE + " Applications by email are not accepted.",
    INVITE + " We only accept applications through our careers portal.",
    INVITE + " This email application route is no longer available.",
])
def test_only_positive_unambiguous_employer_instruction(vacancy, text, monkeypatch):
    client, role, _ = vacancy
    original_offer = preview(client, role).json()
    attempts = []
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda *args: attempts.append(args))
    with store.session() as conn:
        conn.execute("UPDATE jobs SET description=?", (text,))
    assert preview(client, role).status_code == 409
    assert send(client, role, original_offer).status_code == 409
    assert attempts == []
    assert 'id="email-application"' not in client.get("/autofill", params={"job": role.fingerprint}).text


def test_requires_latest_approval_active_job_same_origin_and_owner(vacancy, monkeypatch):
    client, role, version = vacancy
    packet = preview(client, role).json()
    assert client.post(ROOT + "/send", headers={"Origin": "http://outside.example", "X-RoleTrail":"local"},
                       json={"job":role.fingerprint, "preview_id":packet["preview_id"], "confirmed":True}).status_code == 403
    monkeypatch.setattr(config, "is_owner_database", lambda path: False)
    assert not preview(client, role).json()["sender"]
    assert send(client, role, packet).status_code == 409
    monkeypatch.setattr(config, "is_owner_database", lambda path: True)
    edited = {"job":role.fingerprint, "master":MASTER + "\nEducation", "jd":"Python APIs", "base_id":version}
    client.post("/api/resume/versions", headers=ORIGIN, json=edited).raise_for_status()
    assert send(client, role, packet).status_code == 409
    with store.session() as conn:
        conn.execute("UPDATE jobs SET status='closed'")
    assert preview(client, role).status_code == 409


def test_uncertain_attempt_cannot_duplicate_and_can_reconcile_evidence(vacancy, monkeypatch):
    client, role, _ = vacancy
    packet = preview(client, role).json()
    started, release = threading.Event(), threading.Event()
    attempts = []

    def timeout_after_data(*args):
        attempts.append(True)
        started.set()
        assert release.wait(10)
        raise mail_digest.MailError("lost acknowledgement")

    monkeypatch.setattr(mail_digest, "send_to_mailbox", timeout_after_data)
    with ThreadPoolExecutor() as pool:
        first = pool.submit(send, client, role, packet)
        assert started.wait(5)
        pending = send(client, role, packet).json()
        assert pending["status"] == "reserved"
        with tracker.session(write=True) as conn:
            with pytest.raises(ValueError, match="awaiting delivery"):
                tracker.record_sent(conn, pending["app"], at="2025-12-01T12:00:00Z", channel="email_application", source="none")
        release.set()
        receipt = first.result().json()
    assert receipt["status"] == "uncertain"
    assert send(client, role, packet).json() == receipt and len(attempts) == 1
    with tracker.session() as conn:
        assert not tracker.row(conn, receipt["app"])["applied_at"]
    request = {"app":receipt["app"], "message_id":receipt["message_id"], "provider_confirmed":True}
    assert client.post(ROOT + "/confirm-acceptance", headers=ORIGIN, json=request).json()["status"] == "accepted"
    assert client.post(ROOT + "/confirm-acceptance", headers=ORIGIN, json=request).json()["status"] == "accepted"
    with tracker.session() as conn:
        tracked = tracker.row(conn, receipt["app"])
        assert "confirmed by owner" in tracked["receipt"] and tracked["resume_sha256"] == packet["sha"]


def test_definite_refusal_can_retry_without_duplicate_tracker_record(vacancy, monkeypatch):
    client, role, _ = vacancy
    packet = preview(client, role).json()

    def refused(*args):
        raise mail_digest.DefinitelyUnsent("refused")
    monkeypatch.setattr(mail_digest, "send_to_mailbox", refused)
    first = send(client, role, packet).json()
    assert first["status"] == "refused"
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda *args: None)
    second = send(client, role, packet).json()
    assert second["status"] == "accepted" and first["app"] == second["app"]
    assert first["message_id"] != second["message_id"]


def test_external_tracker_change_during_send_keeps_both_receipts(vacancy, monkeypatch):
    client, role, _ = vacancy
    packet = preview(client, role).json()
    def legacy_writer(*args):
        with store.session() as conn:
            conn.execute("UPDATE applications SET outcome='interview',channel='referral',applied_at='2025-05-15T09:00:00Z'")
    monkeypatch.setattr(mail_digest, "send_to_mailbox", legacy_writer)
    receipt = send(client, role, packet).json()
    assert receipt["status"] == "accepted_review"
    assert send(client, role, packet).json() == receipt
    with tracker.session() as conn:
        item = tracker.row(conn, receipt["app"])
        assert (item["outcome"], item["channel"], item["applied_at"]) == ("interview", "referral", "2025-05-15T09:00:00Z")
        assert conn.execute("SELECT sha FROM tracker_files").fetchone()[0] == packet["sha"]
        assert conn.execute("SELECT count(*) FROM application_email_receipts").fetchone()[0] == 1


def test_failed_message_build_never_claims_a_delivery(vacancy, monkeypatch):
    client, role, _ = vacancy
    packet = preview(client, role).json()
    def bad_attachment(*args, **kwargs):
        raise ValueError("malformed attachment")
    monkeypatch.setattr(delivery.EmailMessage, "add_attachment", bad_attachment)
    assert send(client, role, packet).status_code == 422
    with store.session() as conn:
        assert not conn.execute("SELECT 1 FROM applications").fetchone()
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='application_email_receipts'").fetchone():
            assert not conn.execute("SELECT 1 FROM application_email_receipts").fetchone()


def test_second_verified_board_alias_reuses_one_application(vacancy, monkeypatch):
    client, role, _ = vacancy
    deliveries = []
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda *args: deliveries.append(args[-1]))
    with store.session() as conn:
        role.req_id = "REF-43"
        store.upsert_job(conn, role)
    first = send(client, role, preview(client, role).json()).json()
    assert first["status"] == "accepted"
    ident = "11223344-5566-7788-99aa-bbccddeeff00"
    secondary = JobPosting("ashby:synthetic", role.company, role.title, role.location,
                           "https://jobs.ashbyhq.com/synthetic/" + ident, req_id=role.req_id,
                           description=role.description, board_posting_id=ident)
    with store.session() as conn:
        store.upsert_job(conn, secondary)
    details = client.get("/api/catalog/jobs/" + secondary.fingerprint).json()["job"]
    assert {role.fingerprint, secondary.fingerprint} <= set(details["alias_ids"])
    assert send(client, secondary, preview(client, secondary).json()).json() == first
    assert deliveries == ["hiring@example.test"]
    with store.session() as conn:
        conn.execute("UPDATE jobs SET description='Email your résumé to conflicting@example.test.' WHERE fingerprint=?",
                     (secondary.fingerprint,))
    assert preview(client, role).status_code == 409


@pytest.mark.parametrize("seed", ["older_applied", "wrong_manual_role", "two_drafts", "other_board_alias"])
def test_preflight_blocks_conflicting_ledger_before_smtp(vacancy, monkeypatch, seed):
    client, role, _ = vacancy
    calls = []
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda *args: calls.append(args))
    with tracker.session(write=True) as conn:
        job_id = conn.execute("SELECT id FROM jobs WHERE fingerprint=?", (role.fingerprint,)).fetchone()[0]
        if seed == "wrong_manual_role":
            tracker.add_external(conn, role.company, "Unrelated existing role", role.url)
        else:
            earlier = store.record_application(conn, job_id=job_id, company=role.company, role=role.title)
            if seed != "two_drafts":
                tracker.record_sent(conn, earlier, at="2025-01-01T00:00:00Z", channel="careers_page", source="none")
            if seed == "other_board_alias":
                role.req_id = "EARLY-45"
                store.upsert_job(conn, role)
                ident = "11223344-5566-7788-99aa-bbccddeeff00"
                role = JobPosting("ashby:synthetic", role.company, role.title, role.location,
                                  "https://jobs.ashbyhq.com/synthetic/" + ident, req_id=role.req_id,
                                  description=role.description, board_posting_id=ident)
                job_id, _ = store.upsert_job(conn, role)
            store.record_application(conn, job_id=job_id, company=role.company, role=role.title)
    def snapshot():
        with tracker.session() as conn:
            return tuple(tuple(tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1"))
                         for table in ("applications", "tracker_details", "tracker_history", "tracker_files"))
    before = snapshot()
    result = send(client, role, preview(client, role).json())
    assert result.status_code == 409, result.text
    assert calls == [] and snapshot() == before


def test_unique_matching_manual_draft_can_receive_exact_email(vacancy, monkeypatch):
    client, role, _ = vacancy
    with tracker.session(write=True) as conn:
        manual = tracker.add_external(conn, role.company, role.title, role.url)
    calls = []
    monkeypatch.setattr(mail_digest, "send_to_mailbox", lambda settings, message, to: calls.append(to))
    receipt = send(client, role, preview(client, role).json()).json()
    assert (receipt["status"], receipt["app"]) == ("accepted", manual)
    assert calls == ["hiring@example.test"]
