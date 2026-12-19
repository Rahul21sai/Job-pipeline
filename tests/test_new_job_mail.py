"""Exercise daily owner digests with a synthetic catalog and fake transports."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import smtplib
import sqlite3
from unittest.mock import MagicMock

import pytest

from jobfinder import (config, connector_vault, mail_digest, monitor_delivery, new_job_mail as alerts,
                       notify, provider_setup_service as providers, store)

NOW = datetime(2026, 12, 19, 9, tzinfo=timezone(timedelta(hours=5, minutes=30)))
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
PROVIDER_STATUS = providers.status


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    path = tmp_path / "alerts.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    store.connect(path).close()
    monkeypatch.setenv("JF_NEW_JOB_EMAIL_ENABLED", "true")
    monkeypatch.setenv("JF_NEW_JOB_TELEGRAM_ENABLED", "false")
    monkeypatch.delenv("JF_NEW_JOB_DIGEST_HOUR", raising=False)
    account = dict(JF_OWNER_EMAIL="owner@example.test", JF_SMTP_HOST="smtp.example.test",
                   JF_SMTP_PORT="465", JF_SMTP_USER="owner@example.test",
                   JF_SMTP_PASSWORD="fake", JF_SMTP_TLS="implicit")
    monkeypatch.setattr(providers, "auth_snapshot", lambda p: account if p == "email" else {"fake": "chat"})
    monkeypatch.setattr(providers, "status", lambda p: {"verification": "verified"})
    smtp = MagicMock()
    smtp.send_message.return_value = {}
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **kw: smtp)
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **kw: pytest.fail("unexpected SMTP"))
    monkeypatch.setattr(monitor_delivery, "deliver", lambda *_: pytest.fail("unexpected Telegram"))
    return smtp


def execute(sql, args=()):
    with closing(sqlite3.connect(config.DB_PATH, timeout=0.5)) as db, db:
        return db.execute(sql, args).fetchall()


def job(key, *, status="new", eligibility="eligible", when=NOW, url=None):
    stamp = mail_digest._stamp(when)
    execute("""INSERT INTO jobs(fingerprint, source, company, title, location, url,
               first_seen, last_seen, assessed_at, eligibility, status)
               VALUES (?, 'greenhouse', 'Example', 'Software Engineer I', 'Bengaluru, India',
                       ?, ?, ?, ?, ?, ?)""",
            (key, url or "https://example.test/jobs/" + key, stamp, stamp, stamp, eligibility, status))


def test_previews_never_access_accounts_or_change_catalog(inbox, monkeypatch, capsys):
    monkeypatch.delenv("JF_NEW_JOB_EMAIL_ENABLED")
    monkeypatch.setattr(providers, "auth_snapshot", lambda *_: pytest.fail("read an account"))
    assert alerts.tick() == "disabled"
    job("sample", when=datetime.now(timezone.utc))
    assert alerts.main([]) == alerts.main(["--dry-run"]) == alerts.main(["--telegram-preview"]) == 0
    assert "https://example.test/jobs/sample" in capsys.readouterr().out
    assert not execute("SELECT name FROM sqlite_master WHERE name LIKE 'job_mail_%'")
    monkeypatch.setattr(alerts, "_local_db", lambda *_: pytest.fail("read catalog"))
    assert alerts.main(["--test-preview"]) == 0
    sample = capsys.readouterr().out
    assert "PREVIEW ONLY" in sample and "example.invalid" in sample
    assert "owner@example.test" not in sample
    with pytest.raises(SystemExit):
        alerts.main(["--send"])
    inbox.send_message.assert_not_called()


def test_only_new_live_unsubmitted_matching_jobs_are_grouped_for_owner(inbox):
    job("existing")
    assert alerts.tick(now=NOW-HOUR) == "email=enrolled"
    job("one")
    job("echo", url="https://example.test/jobs/one?utm_source=feed")
    job("two")
    job("noteligible", eligibility="needs_eyeball")
    job("gone", status="closed")
    job("applied", status="applied")
    job("unsafe", url="javascript:alert(1)")
    job("missing")
    execute("UPDATE jobs SET missing_since=1 WHERE fingerprint='missing'")
    assert alerts.tick(now=NOW) == "email=accepted 2"
    ((message,), envelope) = inbox.send_message.call_args
    assert envelope == {"from_addr": "owner@example.test", "to_addrs": ["owner@example.test"]}
    assert str(message["From"]) == str(message["To"]) == "owner@example.test"
    assert message["Bcc"] is None and message["Cc"] is None
    assert message.get_content().count("/jobs/") == 2
    assert "/jobs/one" in message.get_content() and "/jobs/two" in message.get_content()
    execute("UPDATE jobs SET assessed_at=?", (mail_digest._stamp(NOW + HOUR),))
    job("three", when=NOW+HOUR)
    assert alerts.tick(now=NOW+HOUR) == "email=waiting"
    assert alerts.tick(now=NOW+DAY-HOUR) == "email=waiting"
    # Laptop sleeps through the next morning. Discovery was over 24h ago.
    assert alerts.tick(now=NOW+DAY+6*HOUR) == "email=accepted 1"
    assert "/jobs/three" in inbox.send_message.call_args.args[0].get_content()
    assert alerts.tick(now=NOW+2*DAY) == "email=empty"
    assert inbox.send_message.call_count == 2


def test_durable_claim_precedes_smtp_and_lost_ack_requires_review(inbox):
    alerts.tick(now=NOW-HOUR)
    job("one")
    observed = []

    def lost_reply(*args, **kwargs):
        observed.append(alerts.tick(now=NOW))
        raise smtplib.SMTPServerDisconnected("private details")

    inbox.send_message.side_effect = lost_reply
    status = alerts.tick(now=NOW)
    assert status.startswith("email=held ") and "private" not in status and observed == [status]
    assert alerts.tick(now=NOW+DAY) == status
    assert alerts.main(["--resolve-accepted", status.split()[1]]) == 0
    assert alerts.tick(now=NOW+DAY) == "email=empty"
    inbox.send_message.assert_called_once()


def test_definite_refusal_releases_items_but_throttles_attempts(inbox):
    alerts.tick(now=NOW-HOUR)
    job("one")
    inbox.send_message.return_value = {"owner@example.test": (550, "refused")}
    assert alerts.tick(now=NOW) == "email=refused"
    job("two")
    assert alerts.tick(now=NOW+HOUR/2) == "email=waiting"
    inbox.send_message.return_value = {}
    assert alerts.tick(now=NOW+HOUR) == "email=accepted 2"
    assert inbox.send_message.call_count == 2


def test_verified_unsent_release_requires_exact_batch_and_never_sends(inbox):
    alerts.tick(now=NOW-HOUR)
    job("one")
    inbox.send_message.side_effect = TimeoutError()
    status = alerts.tick(now=NOW)
    assert status.startswith("email=held ") and status.split()[1] in alerts.preview(now=NOW)
    assert alerts.main(["--resolve-unsent", "different"]) == 1
    assert alerts.tick(now=NOW) == status
    assert alerts.main(["--resolve-unsent", status.split()[1]]) == 0
    inbox.send_message.assert_called_once()


def test_distinct_employer_ids_can_share_the_same_application_link(inbox):
    alerts.tick(now=NOW-HOUR)
    for key in ("board:1", "board:2"):
        job(key, url="https://example.test/positions/apply")
    assert alerts.tick(now=NOW) == "email=accepted 2"
    inbox.send_message.assert_called_once()


def test_catalog_change_before_reservation_cancels_stale_mail(inbox, monkeypatch):
    alerts.tick(now=NOW-HOUR)
    job("one")

    def changed(_):
        execute("UPDATE jobs SET status='applied'")
        return {"verification": "verified"}

    monkeypatch.setattr(providers, "status", changed)
    assert alerts.tick(now=NOW) == "email=waiting"
    assert alerts.tick(now=NOW+HOUR) == "email=empty"
    inbox.send_message.assert_not_called()


def test_hosted_worker_cannot_use_local_channel(inbox, monkeypatch):
    monkeypatch.setattr(config, "hosted", lambda: True)
    assert alerts.tick(now=NOW) == "disabled"
    with pytest.raises(mail_digest.MailError):
        alerts.preview()
    inbox.send_message.assert_not_called()


def test_independent_channel_receipts_and_custom_hour(inbox, monkeypatch):
    telegram = MagicMock(return_value=monitor_delivery.Delivery("accepted"))
    monkeypatch.setattr(monitor_delivery, "deliver", telegram)
    monkeypatch.setenv("JF_NEW_JOB_TELEGRAM_ENABLED", "true")
    monkeypatch.setenv("JF_NEW_JOB_DIGEST_HOUR", "11")
    assert alerts.tick(now=NOW-HOUR) == "email=enrolled telegram=enrolled"
    job("one")
    inbox.send_message.side_effect = TimeoutError()
    assert alerts.tick(now=NOW) == "email=waiting telegram=waiting"
    status = alerts.tick(now=NOW+2*HOUR)
    assert status.startswith("email=held ") and status.endswith("telegram=accepted 1")
    text = telegram.call_args.args[0]
    assert "https://example.test/jobs/one" in text and "http://127.0.0.1:" in text and "/jobs" in text
    assert alerts.tick(now=NOW+3*HOUR).endswith("telegram=waiting")
    assert alerts.tick(now=NOW+DAY+2*HOUR).endswith("telegram=empty")
    telegram.assert_called_once()
    inbox.send_message.assert_called_once()


def test_unverified_contacts_are_held_without_sending(inbox, monkeypatch):
    monkeypatch.setenv("JF_NEW_JOB_TELEGRAM_ENABLED", "true")
    monkeypatch.setattr(providers, "status", lambda p: {"verification": "untested"})
    alerts.tick(now=NOW-HOUR)
    job("one")
    assert alerts.tick(now=NOW) == "email=unverified telegram=unverified"
    assert not execute("SELECT job_id FROM job_mail_items")
    inbox.send_message.assert_not_called()


def test_verification_is_bound_to_the_exact_owner_account(inbox, monkeypatch):
    monkeypatch.setattr(providers, "status", PROVIDER_STATUS)
    monkeypatch.setattr(providers, "fingerprint", lambda data, **kw: data["JF_OWNER_EMAIL"])
    monkeypatch.setattr(connector_vault, "receipt", lambda provider, key:
                        ("verified", "today") if key == "owner@example.test" else None)
    alerts.tick(now=NOW-HOUR)
    job("one")
    account = providers.auth_snapshot("email")
    account["JF_OWNER_EMAIL"] = "changed@example.test"
    assert alerts.tick(now=NOW) == "email=unverified"
    inbox.send_message.assert_not_called()
    account["JF_OWNER_EMAIL"] = "owner@example.test"
    assert alerts.tick(now=NOW) == "email=accepted 1"
    assert inbox.send_message.call_args.kwargs["to_addrs"] == ["owner@example.test"]


def test_telegram_alone_honors_retry_after_and_keeps_ambiguous_batch(inbox, monkeypatch):
    monkeypatch.setenv("JF_NEW_JOB_EMAIL_ENABLED", "false")
    monkeypatch.setenv("JF_NEW_JOB_TELEGRAM_ENABLED", "true")
    telegram = MagicMock(side_effect=[monitor_delivery.Delivery("deferred", 7200),
                                      monitor_delivery.Delivery("uncertain")])
    monkeypatch.setattr(monitor_delivery, "deliver", telegram)
    alerts.tick(now=NOW-HOUR)
    job("one")
    assert alerts.tick(now=NOW) == "telegram=refused"
    assert alerts.tick(now=NOW+HOUR) == "telegram=waiting"
    status = alerts.tick(now=NOW+2*HOUR)
    assert status.startswith("telegram=held ") and alerts.tick(now=NOW+DAY) == status
    assert telegram.call_count == 2
    inbox.send_message.assert_not_called()


def test_telegram_preserves_count_and_local_catalog_link_when_full(inbox, monkeypatch):
    from tools import local_session

    monkeypatch.setattr(local_session, "address", lambda: "http://127.0.0.1:8766/")
    row = {"company": "Example", "title": "Software Engineer I \U0001f600", "location": "Bengaluru",
           "first_seen": "today", "url": "https://example.test/jobs/one"}
    _, text = alerts._content("telegram", [("x", row)] * 100)
    assert len(text.encode("utf-16-le")) // 2 <= notify.TELEGRAM_LIMIT
    assert "100 new eligible jobs" in text and "more in the catalog" in text
    assert text.endswith("http://127.0.0.1:8766/jobs")
