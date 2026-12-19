"""Opt-in daily owner digests. All previews are offline."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from uuid import uuid4

CHANNELS = {"email": "JF_NEW_JOB_EMAIL_ENABLED", "telegram": "JF_NEW_JOB_TELEGRAM_ENABLED"}


def test_preview():
    """No provider or configuration imports, mailbox lookup, database access or transport."""
    return (
        "PREVIEW ONLY | No messages sent\n"
        "To: Configured owner mailbox only\n"
        "Subject: RoleTrail | Owner inbox test\n\n"
        "This is a test of RoleTrail job alerts. The example below is fictional.\n\n"
        "Example Company / Software Engineer I / Bengaluru, India\n"
        "https://example.invalid/jobs/example-1\n\n"
        "No application was submitted. No reply is needed.\n\n"
        "Telegram preview | Owner private chat only\n"
        "RoleTrail | 1 example job\nExample Company / Software Engineer I\n"
        "On this PC: http://127.0.0.1:8765/jobs"
    )


def _local_db(write):
    from . import config, mail_digest

    if config.hosted():
        raise mail_digest.MailError("Daily alerts are local only.")
    return mail_digest._open(config.DB_PATH, write)


def _state(db, channel):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_mail_state'").fetchone():
        return db.execute("SELECT * FROM job_mail_state WHERE channel=?", (channel,)).fetchone()


def _enroll(db, channel):
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS job_mail_state(
            channel TEXT PRIMARY KEY, baseline INTEGER NOT NULL,
            completed TEXT NOT NULL DEFAULT '', retry_at INTEGER NOT NULL DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS job_mail_items(
            channel TEXT NOT NULL, job_id INTEGER NOT NULL, vacancy TEXT NOT NULL,
            batch TEXT NOT NULL, reserved_at INTEGER NOT NULL, accepted_at INTEGER,
            PRIMARY KEY(channel, job_id), UNIQUE(channel, vacancy))""")
        # Job IDs increase monotonically. Edits and reassessments retain their ID.
        db.execute("""INSERT OR IGNORE INTO job_mail_state(channel,baseline)
                      SELECT ?, coalesce(max(id),0) FROM jobs""", (channel,))


def _matches(db, channel, state, now):
    from . import alert_policy, eligibility, mail_digest, market, store, tracker
    from .discover.base import posting_url_alias
    from .profile import load_profile
    from .vacancy_identity import company_key

    # A rolling 24-hour cutoff would lose jobs when the machine sleeps through
    # a scheduled time. After enrollment, the per-channel ledger defines newness.
    cutoff = mail_digest._stamp(now)
    floor = "" if state else mail_digest._stamp(now - timedelta(days=1))
    rows = db.execute(f"""SELECT j.* FROM jobs j WHERE j.id>? AND j.eligibility='eligible'
        AND j.first_seen BETWEEN ? AND ? AND j.assessed_at<=? AND j.missing_since IS NULL
        AND {store.active_job_sql('j')} AND {store.verified_eligibility_sql('j')}
        ORDER BY j.fit_score DESC, j.first_seen DESC, j.id""",
        (state["baseline"] if state else 0, floor, cutoff, cutoff)).fetchall()
    if not rows:
        return []
    profile = load_profile()
    submitted = tracker.submitted_fingerprints(db)
    manual = tracker.manual_submissions(db, alert_rows=rows)
    matches, seen = [], set()
    for job in map(dict, rows):
        url = market.public_link(job["url"])
        if not url or job["fingerprint"] in submitted:
            continue
        # Distinct authoritative IDs can share a generic application link.
        key = (job["fingerprint"] if job["fingerprint"].startswith("board:")
               else posting_url_alias(url))
        if not key or key in seen:
            continue
        if state and db.execute("""SELECT 1 FROM job_mail_items
                WHERE channel=? AND (job_id=? OR vacancy=?)""", (channel, job["id"], key)).fetchone():
            continue
        if (not eligibility.matches_target_title(job["title"], profile)
                or tracker.posting_key(url) in manual.get(company_key(job["company"]), ())
                or alert_policy.ruled_out(job, lambda: profile, today=now)):
            continue
        seen.add(key)
        matches.append((key, job))
    return matches


def _content(channel, rows):
    from . import mail_digest, notify

    subject = f"RoleTrail | {len(rows)} new eligible job{'s' if len(rows) != 1 else ''}"
    blocks = []
    for _, job in rows:
        title = " / ".join(mail_digest._clean(job[k]) for k in ("company", "title", "location"))
        blocks.append(f"{title}\nFirst seen by RoleTrail at {job['first_seen']}\n{job['url']}")
    if channel == "email":
        body = ["These jobs matched your saved preferences. Discovery time can differ from "
                "the employer's posting date.", *blocks,
                "Check the employer listing before applying. No application was sent."]
        return subject, "\n\n".join(body)

    from tools.local_session import address

    # address() accepts an exact loopback URL and port only. Leave room for
    # the local catalog link and never cut a job URL or split a Unicode character.
    footer = "\n\nAll jobs on this PC: " + (address() or "http://127.0.0.1:8765/") + "jobs"
    text = subject
    shown = 0
    for block in blocks:
        candidate = text + "\n\n" + block
        if len((candidate + footer).encode("utf-16-le")) // 2 + 64 <= notify.TELEGRAM_LIMIT:
            text = candidate
            shown += 1
    if shown < len(rows):
        text += f"\n\n{len(rows)-shown} more in the catalog."
    return subject, text + footer


def _pending(db, channel):
    row = db.execute("""SELECT batch FROM job_mail_items
                        WHERE channel=? AND accepted_at IS NULL LIMIT 1""", (channel,)).fetchone()
    return row[0] if row else None


def preview(*, channel="email", now=None):
    """Read saved results without checking accounts, claiming jobs or sending."""
    with closing(_local_db(False)) as db:
        db.execute("BEGIN")
        state = _state(db, channel)
        note = "Sample from the past 24 hours. Enrollment skips the existing catalog."
        if state:
            note = "Unsent candidates for the next daily check."
            if pending := _pending(db, channel):
                note = f"Delivery held for unresolved batch {pending}."
        rows = _matches(db, channel, state, now or datetime.now().astimezone())
    subject, body = _content(channel, rows)
    header = f"Subject: {subject}\n\n" if channel == "email" else ""
    return f"PREVIEW ONLY | {channel} | No message sent\n{note}\n{header}" + (
        body if rows else "No new eligible listings in the saved results.")


def _resolve(db, batch, accepted, now, retry=0):
    from . import mail_digest

    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT channel FROM job_mail_items
                            WHERE batch=? AND accepted_at IS NULL LIMIT 1""", (batch,)).fetchone()
        if not row:
            raise mail_digest.MailError("No such pending batch.")
        if accepted:
            db.execute("UPDATE job_mail_items SET accepted_at=? WHERE batch=?", (now, batch))
        else:
            db.execute("DELETE FROM job_mail_items WHERE batch=?", (batch,))
            db.execute("UPDATE job_mail_state SET completed='',retry_at=? WHERE channel=?",
                       (now + max(3600, retry), row[0]))


def _deliver(channel, subject, body, now):
    from . import mail_digest, monitor_delivery

    if channel == "telegram":
        result = monitor_delivery.deliver(body)
        return result.status, result.retry_after
    settings = mail_digest.Settings.load()
    message = EmailMessage()
    message["To"] = message["From"] = settings.owner
    message["Date"] = format_datetime(now)
    message["Message-ID"] = make_msgid(domain=settings.owner.rsplit("@", 1)[-1])
    message["Subject"] = subject
    message.set_content(body)
    try:
        mail_digest._smtp(settings, message)
    except mail_digest.DefinitelyUnsent:
        return "deferred", 0
    return "accepted", 0


def _process(db, channel, now, hour):
    from . import connector_vault, provider_setup_service as providers

    stamp, day = int(now.timestamp()), now.date().isoformat()
    version = db.execute("PRAGMA data_version").fetchone()[0]
    state = _state(db, channel)
    if not state:
        _enroll(db, channel)
        return "enrolled"
    if pending := _pending(db, channel):
        return f"held {pending}"
    if now.hour < hour or state["completed"] >= day or state["retry_at"] > stamp:
        return "waiting"
    rows = _matches(db, channel, state, now)
    provider = "email" if channel == "email" else "telegram_alerts"
    account = providers.auth_snapshot(provider) if rows else None
    with connector_vault.using(provider, account):
        # Pin exactly the identity whose saved verification we checked. Do not
        # run a network probe here or fall back to an unverified replacement.
        if rows:
            if not account or providers.status(provider)["verification"] != "verified":
                return "unverified"
            subject, body = _content(channel, rows)
        batch = uuid4().hex
        with db:
            db.execute("BEGIN IMMEDIATE")
            # A job, application or competing worker changed the catalog while
            # this message was being built. Reevaluate it on the next tick.
            if db.execute("PRAGMA data_version").fetchone()[0] != version:
                return "waiting"
            db.execute("UPDATE job_mail_state SET completed=? WHERE channel=?", (day, channel))
            if not rows:
                return "empty"
            db.executemany("""INSERT INTO job_mail_items(channel,job_id,vacancy,batch,reserved_at)
                              VALUES (?,?,?,?,?)""",
                           ((channel, job["id"], key, batch, stamp) for key, job in rows))
        # Reservation committed before provider I/O. Never replay an unknown result.
        try:
            outcome, retry = _deliver(channel, subject, body, now)
        except Exception:
            return f"held {batch}"
        if outcome not in ("accepted", "deferred"):
            return f"held {batch}"
        _resolve(db, batch, outcome == "accepted", stamp, retry)
        return f"accepted {len(rows)}" if outcome == "accepted" else "refused"


def tick(*, now=None):
    """Check both opt-ins independently. Only the collector should call this."""
    from . import config

    if config.hosted():
        return "disabled"
    now = now or datetime.now().astimezone()
    results = []
    for channel, flag in CHANNELS.items():
        try:
            if config.env(flag).strip().lower() != "true":
                continue
            hour = int(config.env("JF_NEW_JOB_DIGEST_HOUR", "9"))
            if not 0 <= hour < 24 or now.utcoffset() is None:
                raise ValueError("Invalid local schedule")
            with closing(_local_db(True)) as db:
                status = _process(db, channel, now, hour)
        except Exception as exc:
            status = f"unavailable {type(exc).__name__}"
        results.append(f"{channel}={status}")
    return " ".join(results) or "disabled"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="preview local email matches (default)")
    mode.add_argument("--telegram-preview", action="store_true", help="preview local Telegram matches")
    mode.add_argument("--test-preview", action="store_true", help="offline fictional inbox example")
    mode.add_argument("--resolve-accepted", metavar="BATCH")
    mode.add_argument("--resolve-unsent", metavar="BATCH")
    args = parser.parse_args(argv)
    try:
        if args.test_preview:
            print(test_preview())
        elif args.resolve_accepted or args.resolve_unsent:
            with closing(_local_db(True)) as db:
                _resolve(db, args.resolve_accepted or args.resolve_unsent,
                         bool(args.resolve_accepted), int(datetime.now().timestamp()))
            print("Reservation resolved. No messages sent.")
        else:
            print(preview(channel="telegram" if args.telegram_preview else "email"))
    except Exception as exc:
        print(f"Local alert operation failed ({type(exc).__name__}).")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
