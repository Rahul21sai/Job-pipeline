"""Daily personal email summarising saved matches. Preview is the default."""

from __future__ import annotations

import argparse
import json
import re
import smtplib
import sqlite3
import ssl
import sys
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import alert_policy, config, connector_vault, eligibility, market, store, tracker
from .profile import load_profile
from .vacancy_identity import company_key


class MailError(Exception):
    """A short, non-secret message suitable for the scheduler log."""


class DefinitelyUnsent(MailError):
    """The SMTP server has not accepted this message. Safe to retry."""


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    tls: str
    owner: str
    username: str
    password: str = field(repr=False)

    @classmethod
    @connector_vault.snapshot("email")
    def load(cls):
        owner = config.env("JF_OWNER_EMAIL").strip()
        try:
            address = Address(addr_spec=owner)
            if (
                not owner.isascii()
                or not address.domain
                or not address.username
                or address.addr_spec != owner
                or re.search(r"[\s,;<>\x00-\x1f\x7f]", owner)
            ):
                raise ValueError
        except (ValueError, IndexError, HeaderParseError):
            raise MailError("Set JF_OWNER_EMAIL to one plain mailbox address.") from None
        mode = config.env("JF_SMTP_TLS", "implicit").strip().lower()
        if mode not in {"implicit", "starttls"}:
            raise MailError("JF_SMTP_TLS must be implicit or starttls.")
        host = config.env("JF_SMTP_HOST").strip()
        password = config.env("JF_SMTP_PASSWORD")
        if not host or not password:
            raise MailError("Set JF_SMTP_HOST and JF_SMTP_PASSWORD in the private environment.")
        try:
            port = int(config.env("JF_SMTP_PORT", "465" if mode == "implicit" else "587"))
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            raise MailError("JF_SMTP_PORT must be a valid TCP port.") from None
        return cls(host, port, mode, owner, config.env("JF_SMTP_USER", owner), password)


def _zone(name):
    # Windows does not always ship the IANA database. These two zones cover
    # the default and UTC without adding an optional dependency.
    if name in {"Asia/Kolkata", "Asia/Calcutta"}:
        return timezone(timedelta(hours=5, minutes=30), name)
    if name in {"UTC", "Etc/UTC"}:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        raise MailError(
            "Time zone unavailable. Use Asia/Kolkata, UTC, or install IANA tzdata."
        ) from None


def _smtp(settings, message):
    # Personal alerts always address the owner, independent of message headers.
    return send_to_mailbox(settings, message, settings.owner)


def send_to_mailbox(settings, message, mailbox):
    """Deliver to one prevalidated envelope recipient over authenticated TLS."""
    smtp = None
    ctx = ssl.create_default_context()
    try:
        if settings.tls == "implicit":
            smtp = smtplib.SMTP_SSL(settings.host, settings.port, timeout=20, context=ctx)
        else:
            smtp = smtplib.SMTP(settings.host, settings.port, timeout=20)
            smtp.starttls(context=ctx)
        smtp.login(settings.username, settings.password)
    except (OSError, smtplib.SMTPException, ValueError, UnicodeError):
        if smtp is not None:
            smtp.close()
        raise DefinitelyUnsent(
            "SMTP setup failed before sending. Check your private settings."
        ) from None
    try:
        refused = smtp.send_message(message, from_addr=settings.owner, to_addrs=[mailbox])
        if refused:
            raise DefinitelyUnsent("The SMTP server refused the mailbox.")
    except (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused):
        raise DefinitelyUnsent("The SMTP server refused this message.") from None
    except (OSError, smtplib.SMTPException):
        raise MailError(
            "SMTP acknowledgement missing. Check delivery before resolving the reservation."
        ) from None
    finally:
        # A successful DATA response means acceptance. QUIT is not another
        # acknowledgement and must not trigger a second delivery attempt.
        smtp.close()


def _open(path, writable):
    from . import database
    conn = database.connect(path, read_only=not writable, must_exist=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS owner_digest (
        day TEXT PRIMARY KEY, floor TEXT NOT NULL, state TEXT NOT NULL
        CHECK(state IN ('reserved', 'sent')))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS owner_digest_items (
        day TEXT NOT NULL REFERENCES owner_digest(day) ON DELETE CASCADE,
        job_id INTEGER NOT NULL, bucket TEXT NOT NULL, assessed_at TEXT NOT NULL,
        PRIMARY KEY(job_id, bucket, assessed_at))""")


def _clean(s):
    return " ".join(str(s or "").split())


def _web_url(s):
    url = _clean(s)
    try:
        p = urlsplit(url)
        if p.scheme in {"http", "https"} and p.hostname and p.username is None and " " not in url:
            return url
    except ValueError:
        pass
    return ""


def _body(rows, day, evidence):
    groups = defaultdict(list)
    for row in rows:
        info = market.segment(row, evidence=evidence)
        section = "Matches" if row["eligibility"] == "eligible" else "Needs your review"
        if row["eligibility"] == "eligible" and info["market"] in {
            "remote_us",
            "remote_other",
            "remote_unknown",
            "unknown",
            "international",
        }:
            section = "Confirm location or work eligibility"
        groups[section, info["market_label"]].append((row, info))
    lines = [f"RoleTrail | {day}", "New results from your saved job assessments."]
    if not groups:
        lines.append("No new matches or review items in the saved results for this digest.")
    priority = {"Matches": 0, "Needs your review": 1, "Confirm location or work eligibility": 2}
    for (section, label), entries in sorted(
        groups.items(), key=lambda pair: (priority[pair[0][0]], pair[0][1])
    ):
        lines.extend(["", f"{section} | {label} ({len(entries)})"])
        for row, info in entries:
            try:
                reasons = json.loads(row["eligibility_reasons"] or "[]")
            except ValueError:
                reasons = []
            checks = (
                eligibility.explain([r for r in reasons if isinstance(r, str)])
                if isinstance(reasons, list)
                else []
            )
            why = " | ".join(_clean(c["text"]) for c in checks if c.get("text"))
            lines.append(
                f"- {_clean(row['company'])} / {_clean(row['title'])} / "
                f"{_clean(row['location']) or 'Location unspecified'}"
            )
            tags = info.get("company_tags") or []
            lines.append(f"  Source: {info['source_label']}. " + ", ".join(tags))
            if info["source_url"]:
                lines.append(f"  {info['source_url']}")
            for proof in info.get("proofs", []):
                link = _web_url(proof.get("url"))
                if link:
                    lines.append(f"  {_clean(proof.get('label'))}: {link}")
            lines.append(
                f"  Employer posted: {_clean(info['posted_at']) or 'unknown'}. "
                f"First seen by RoleTrail: {_clean(row['first_seen']) or 'unknown'}."
            )
            if why:
                lines.append(f"  {why}")
            if url := _web_url(row["url"]):
                lines.append(f"  {url}")
    lines.extend(
        [
            "",
            "Posting dates are shown as supplied. Open the posting to confirm it is still available.",
        ]
    )
    return "\n".join(lines)


def _stamp(d):
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


def _snapshot(conn, now, has_ledger):
    floor = None
    if has_ledger:
        floor = conn.execute("SELECT MIN(floor) FROM owner_digest").fetchone()[0]
    floor = floor or _stamp(now - timedelta(days=1))
    skip = (
        """AND NOT EXISTS (SELECT 1 FROM owner_digest_items i WHERE
        i.job_id=j.id AND i.bucket=j.eligibility AND i.assessed_at=j.assessed_at)"""
        if has_ledger
        else ""
    )
    # A standalone preview can open older snapshots without migrating them.
    active = (store.active_job_sql("j") if "delisted_at" in store._table_columns(conn, "jobs")
              else "1=1")
    # Only the gate assigns eligibility. A better fit score cannot override it.
    # Keep the initial floor: a long-running scan can commit after an email has
    # been sent even when it stamped a job before that email's cutoff.
    rows = conn.execute(
        f"""SELECT j.* FROM jobs j
        WHERE eligibility IN ('eligible', 'needs_eyeball')
        AND assessed_at >= ? AND assessed_at <= ? AND {active}
        AND {store.verified_eligibility_sql('j')} {skip}
        ORDER BY assessed_at DESC, fit_score DESC, id""",
        (floor, _stamp(now)),
    ).fetchall()
    if not rows:
        return floor, []
    profile = load_profile()
    submitted = tracker.submitted_fingerprints(conn)
    manual = tracker.manual_submissions(conn, alert_rows=rows)
    matches = []
    for job in map(dict, rows):
        if job["fingerprint"] in submitted or not eligibility.matches_target_title(job["title"], profile):
            continue
        if manual and tracker.posting_key(job["url"]) in manual.get(company_key(job["company"]), ()):
            continue
        if not alert_policy.ruled_out(job, lambda: profile, today=now):
            matches.append(job)
    return floor, matches


def run(path, *, send=False, now=None, zone="Asia/Kolkata", deliver=_smtp, coverage=""):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("an aware timestamp is required")
    day = now.astimezone(_zone(zone)).date().isoformat()
    evidence = market.load_evidence()
    with closing(_open(path, send)) as conn:
        conn.execute("BEGIN IMMEDIATE" if send else "BEGIN")
        if send:
            _tables(conn)
            pending = conn.execute("SELECT day FROM owner_digest WHERE state='reserved'").fetchone()
            if pending:
                raise MailError(
                    f"Delivery for {pending[0]} is unresolved. Check the mailbox and scheduler log."
                )
            if conn.execute("SELECT 1 FROM owner_digest WHERE day=?", (day,)).fetchone():
                return f"Daily digest for {day} already accepted. No email sent."
        ledger = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner_digest'"
            ).fetchone()
        )
        floor, rows = _snapshot(conn, now, ledger)
        body = _body(rows, day, evidence)
        if coverage:
            body = coverage + "\n\n" + body
        # Optional tables are installed only when the corresponding workspace is used.
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        followups = []
        if "tracker_details" in tables:
            followups.extend(
                conn.execute(
                    """SELECT a.company,a.role,d.follow_up FROM tracker_details d
                JOIN applications a ON a.id=d.app WHERE d.follow_up<=? AND a.outcome NOT IN
                ('offer','withdrawn','rejected','ghosted') ORDER BY d.follow_up LIMIT 30""",
                    (day,),
                )
            )
        if "outreach_log" in tables:
            followups.extend(
                conn.execute(
                    """SELECT company,role,due FROM outreach_log WHERE due<=?
                AND state IN ('Drafted','Sent by me') ORDER BY due LIMIT 30""",
                    (day,),
                )
            )
        if followups:
            body += "\n\nFollow-ups due (confirm before contacting)\n" + "\n".join(
                f"- {_clean(r[0])} / {_clean(r[1])} / due {r[2]}"
                for r in sorted(followups, key=lambda r: r[2])[:30]
            )
        if "research_signals" in tables:
            articles = conn.execute(
                """SELECT title,url FROM research_signals WHERE kind='funding' AND reviewed=0
              AND published>=? ORDER BY published DESC,id DESC LIMIT 5""",
                ((now.date() - timedelta(days=7)).isoformat(),),
            ).fetchall()
            if articles:
                body += "\n\nFunding headlines to research (openings unconfirmed)\n" + "\n".join(
                    f"- {_clean(r[0])} {_web_url(r[1])}" for r in articles
                )
        if not send:
            return body
        settings = Settings.load()
        message = EmailMessage()
        message["To"] = message["From"] = settings.owner
        message["Date"] = format_datetime(now)
        message["Subject"] = f"RoleTrail | {day} | {len(rows)} new results"
        message["Message-ID"] = make_msgid(domain=settings.owner.rsplit("@", 1)[-1])
        message.set_content(body)
        conn.execute("INSERT INTO owner_digest VALUES (?, ?, 'reserved')", (day, floor))
        conn.executemany(
            "INSERT INTO owner_digest_items VALUES (?,?,?,?)",
            ((day, r["id"], r["eligibility"], r["assessed_at"]) for r in rows),
        )
        conn.commit()  # Claim the local day and its exact rows before any SMTP I/O.
        try:
            deliver(settings, message)
        except DefinitelyUnsent:
            conn.execute("DELETE FROM owner_digest WHERE day=? AND state='reserved'", (day,))
            conn.commit()
            raise
        conn.execute(
            "UPDATE owner_digest SET state='sent' WHERE day=? AND state='reserved'", (day,)
        )
        conn.commit()
        return f"SMTP accepted the daily digest for {day} with {len(rows)} new results."


def resolve(path, day, accepted):
    try:
        date.fromisoformat(day)
    except ValueError:
        raise MailError("Use the reservation date in YYYY-MM-DD format.") from None
    with closing(_open(path, True)) as conn:
        query = "UPDATE owner_digest SET state='sent'" if accepted else "DELETE FROM owner_digest"
        updated = conn.execute(query + " WHERE day=? AND state='reserved'", (day,)).rowcount
        if not updated:
            raise MailError("No unresolved reservation for that date.")
        conn.commit()
    return "Reservation resolved. No email sent."


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=config.DB_PATH, help="local database for preview or recovery")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--send", action="store_true", help="send to the configured owner mailbox")
    group.add_argument(
        "--dry-run", action="store_true", help="print the digest without sending (default)"
    )
    group.add_argument(
        "--resolve-accepted", metavar="DATE", help="mark a verified delivery as accepted"
    )
    group.add_argument(
        "--resolve-unsent", metavar="DATE", help="release a verified unsent reservation"
    )
    args = parser.parse_args(argv)
    try:
        if args.send and not config.is_owner_database(args.db):
            raise MailError(
                "Email delivery requires this checkout's database. "
                "Run from the checkout that owns the records and credentials."
            )
        if args.resolve_accepted or args.resolve_unsent:
            result = resolve(
                args.db, args.resolve_accepted or args.resolve_unsent, bool(args.resolve_accepted)
            )
        else:
            result = run(args.db, send=args.send, zone=config.env("JF_DIGEST_TZ", "Asia/Kolkata"))
    except MailError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError):
        print(
            "Could not access the job or delivery tables. Check the database path and run discovery first.",
            file=sys.stderr,
        )
        return 1
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
