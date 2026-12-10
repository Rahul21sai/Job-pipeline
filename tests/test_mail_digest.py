"""The personal email channel does not require credentials or external I/O in tests."""

import smtplib
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from jobfinder import mail_digest as mail
from jobfinder import store

NOW = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "jobs.db"
    store.connect(path).close()
    return path


@pytest.fixture
def configured(monkeypatch):
    for k, value in {
        "OWNER_EMAIL": "owner@example.test",
        "SMTP_HOST": "smtp.example.test",
        "SMTP_PASSWORD": "test-only",
        "SMTP_PORT": "465",
        "SMTP_TLS": "implicit",
        "SMTP_USER": "sender",
    }.items():
        monkeypatch.setenv("JF_" + k, value)


def job(
    db, title, *, bucket="eligible", stamp=NOW, source="greenhouse", url="https://example.test/job"
):
    with sqlite3.connect(db) as conn:
        conn.execute(
            """INSERT INTO jobs (fingerprint,source,company,title,location,url,
                     eligibility, assessed_at, first_seen, last_seen, posted_at)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                title,
                source,
                "Example",
                title,
                "Bengaluru, India",
                url,
                bucket,
                mail._stamp(stamp),
                mail._stamp(stamp),
                mail._stamp(stamp),
                "2026-12-07",
            ),
        )


def ledger(db):
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT day, state FROM owner_digest ORDER BY day").fetchall()


def test_preview_is_read_only_and_reports_gate_and_posted_date_provenance(db):
    job(db, "Junior software engineer")
    job(db, "ML Engineer", bucket="needs_eyeball", url="javascript:alert(1)")
    job(db, "Irrelevant", bucket="rejected")
    job(db, "Civil Engineer")
    job(db, "Software Engineer in Test", bucket="needs_eyeball")
    job(db, "Not assessed", bucket=None)
    job(db, "Old", stamp=NOW - timedelta(hours=25))
    body = mail.run(db, now=NOW, deliver=lambda *_: pytest.fail("preview used SMTP"))
    assert "2026-12-09" in body
    assert "Junior software engineer" in body and "ML Engineer" in body
    assert "Matches |" in body and "Needs your review |" in body
    assert "https://example.test/job" in body and "javascript:" not in body
    assert "Employer posted: unknown" in body and "2026-12-07" not in body
    assert all(t not in body for t in [
        "Irrelevant", "Not assessed", "Old", "Civil Engineer", "Software Engineer in Test",
    ])
    with sqlite3.connect(db) as conn:
        assert not conn.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'owner_digest%'"
        ).fetchall()


def test_ledger_survives_restart_prevents_duplicate_send_and_catches_up(db, configured):
    messages = []

    def deliver(settings, message):
        assert settings.owner == str(message["From"]) == str(message["To"]) == "owner@example.test"
        assert message["Cc"] is None and message["Bcc"] is None
        messages.append(message)

    job(db, "Backend Engineer I")
    assert "accepted" in mail.run(db, now=NOW, send=True, deliver=deliver)
    job(db, "Software Engineer II", stamp=NOW + timedelta(hours=1))
    assert "already accepted" in mail.run(
        db, now=NOW + timedelta(hours=4), send=True, deliver=deliver
    )
    assert len(messages) == 1
    mail.run(db, now=NOW + timedelta(days=4), send=True, deliver=deliver)
    body = messages[-1].get_content()
    assert "Backend Engineer I" not in body and "Software Engineer II" in body
    assert ledger(db) == [("2026-12-09", "sent"), ("2026-12-13", "sent")]


def test_empty_digest_never_claims_a_scan_succeeded(db, configured):
    deliver = MagicMock()
    mail.run(db, now=NOW, send=True, deliver=deliver)
    text = deliver.call_args.args[1].get_content()
    assert "No new matches" in text and "scan ran" not in text


def test_digest_omits_closed_and_unconfirmed_legacy_degree_matches(db):
    job(db, "Former Software Engineer")
    job(db, "Pending AI Engineer")
    job(db, "Current Backend Engineer")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE jobs SET status='closed' WHERE title='Former Software Engineer'")
        conn.execute("UPDATE jobs SET eligibility_reasons=? WHERE title='Pending AI Engineer'",
                     ('["degree-substitutable: a degree satisfies the 3-year alternative"]',))
    body = mail.run(db, now=NOW)
    assert "Current Backend Engineer" in body
    assert "Former Software Engineer" not in body and "Pending AI Engineer" not in body


def test_definitive_failure_releases_reservation(db, configured):
    job(db, "Backend Engineer")
    with pytest.raises(mail.DefinitelyUnsent):
        mail.run(
            db, now=NOW, send=True, deliver=MagicMock(side_effect=mail.DefinitelyUnsent("Rejected"))
        )
    assert ledger(db) == []
    deliver = MagicMock()
    mail.run(db, now=NOW, send=True, deliver=deliver)
    assert "Backend Engineer" in deliver.call_args.args[1].get_content()


@pytest.mark.parametrize("accepted", [True, False])
def test_ambiguous_delivery_is_never_automatically_resent(db, configured, accepted):
    job(db, "Backend Engineer")
    with pytest.raises(mail.MailError, match="ack"):
        mail.run(
            db, now=NOW, send=True, deliver=MagicMock(side_effect=mail.MailError("missing ack"))
        )
    for when in [NOW, NOW + timedelta(days=1)]:
        with pytest.raises(mail.MailError, match="unresolved"):
            mail.run(db, now=when, send=True, deliver=lambda *_: pytest.fail("duplicate"))
    mail.resolve(db, "2026-12-09", accepted=accepted)
    send = MagicMock()
    mail.run(db, now=NOW, send=True, deliver=send)
    assert send.call_count == (0 if accepted else 1)


def test_overlapping_process_cannot_submit_a_second_message(db, configured):
    def deliver(*_):
        with pytest.raises(mail.MailError, match="unresolved"):
            mail.run(db, now=NOW, send=True, deliver=lambda *_: pytest.fail("duplicate"))

    mail.run(db, now=NOW, send=True, deliver=deliver)
    assert ledger(db) == [("2026-12-09", "sent")]


def test_late_committing_scan_with_old_assessment_timestamp_is_retained(db, configured):
    mail.run(db, now=NOW, send=True, deliver=MagicMock())
    job(db, "Late-committing Software Engineer", stamp=NOW - timedelta(minutes=5))
    deliver = MagicMock()
    mail.run(db, now=NOW + timedelta(days=1), send=True, deliver=deliver)
    assert "Late-committing Software Engineer" in deliver.call_args.args[1].get_content()


def test_changed_bucket_can_alert_again(db, configured):
    job(db, "Transitioning ML Engineer", bucket="needs_eyeball")
    mail.run(db, now=NOW, send=True, deliver=MagicMock())
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE jobs SET eligibility='eligible', assessed_at=?",
            (mail._stamp(NOW + timedelta(hours=1)),),
        )
    deliver = MagicMock()
    mail.run(db, now=NOW + timedelta(days=1), send=True, deliver=deliver)
    text = deliver.call_args.args[1].get_content()
    assert "Matches |" in text and "Transitioning ML Engineer" in text and "Needs your review |" not in text


@pytest.mark.parametrize(
    "value",
    [
        "",
        "owner@",
        "owner@example.test,another@example.test",
        "owner@example.test\nBcc: other@example.test",
    ],
)
def test_no_arbitrary_recipient_list(monkeypatch, configured, value):
    monkeypatch.setenv("JF_OWNER_EMAIL", value)
    with pytest.raises(mail.MailError, match="one plain mailbox"):
        mail.Settings.load()


@pytest.mark.parametrize("mode", ["implicit", "starttls"])
def test_authenticated_tls_envelope_is_pinned_and_no_plaintext_send(configured, monkeypatch, mode):
    monkeypatch.setenv("JF_SMTP_TLS", mode)
    settings = mail.Settings.load()
    smtp = MagicMock()
    smtp.send_message.return_value = {}
    factory = MagicMock(return_value=smtp)
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL" if mode == "implicit" else "SMTP", factory)
    mail._smtp(settings, "message")
    if mode == "starttls":
        smtp.starttls.assert_called_once()
        assert smtp.method_calls[0][0] == "starttls"
    smtp.login.assert_called_once_with("sender", "test-only")
    smtp.send_message.assert_called_once_with(
        "message", from_addr=settings.owner, to_addrs=[settings.owner]
    )
    assert "test-only" not in repr(settings)
    smtp.close.assert_called_once()


def test_smtp_preflight_and_ambiguous_data_response_are_different(monkeypatch, configured):
    smtp = MagicMock()
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", lambda *a, **kw: smtp)
    smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b"private error")
    with pytest.raises(mail.DefinitelyUnsent, match="before sending"):
        mail._smtp(mail.Settings.load(), "message")
    smtp.login.side_effect = None
    smtp.send_message.side_effect = smtplib.SMTPServerDisconnected("after DATA")
    with pytest.raises(mail.MailError, match="acknowledgement") as err:
        mail._smtp(mail.Settings.load(), "message")
    assert not isinstance(err.value, mail.DefinitelyUnsent)
    smtp.send_message.side_effect = smtplib.SMTPDataError(550, b"private error")
    with pytest.raises(mail.DefinitelyUnsent):
        mail._smtp(mail.Settings.load(), "message")


def test_cli_missing_database_fails_without_creating_one(tmp_path, capsys):
    path = tmp_path / "absent.db"
    assert mail.main(["--db", str(path), "--dry-run"]) == 1
    assert not path.exists() and "run discovery first" in capsys.readouterr().err


def test_cli_previews_a_snapshot_but_sends_only_the_checkout_database(
    db, configured, monkeypatch, capsys
):
    checkout_db = db.with_name("checkout.db")
    store.connect(checkout_db).close()
    monkeypatch.setattr(mail.config, "DB_PATH", checkout_db)
    smtp = MagicMock()
    smtp.send_message.return_value = {}
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", lambda *args, **kwargs: smtp)
    before = db.read_bytes()

    assert mail.main(["--db", str(db), "--dry-run"]) == 0
    assert mail.main(["--db", str(db), "--send"]) == 1
    assert "requires this checkout's database" in capsys.readouterr().err
    smtp.send_message.assert_not_called()
    assert db.read_bytes() == before

    assert mail.main(["--send"]) == 0
    smtp.send_message.assert_called_once()


def test_invalid_timezone_is_actionable(db):
    with pytest.raises(mail.MailError, match="Time zone"):
        mail.run(db, now=NOW, zone="Invalid/Zone")


def test_old_match_does_not_promise_remote_employment_eligibility(db):
    job(db, "Software Engineer Remote")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE jobs SET location='United States, Remote'")
    text = mail.run(db, now=NOW)
    assert "Confirm location or work eligibility" in text
    assert "Matches |" not in text
