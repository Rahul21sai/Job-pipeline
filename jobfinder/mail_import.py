"""Preview or import selected .eml exports locally. No inbox, HTTP or SMTP access."""

from __future__ import annotations

import argparse
import hashlib
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import timezone
from email import policy
from email.errors import MessageError
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from . import config, leads, store, tracker

MAX_BYTES, MAX_FILES, MAX_LINKS = 2_000_000, 20, 100
MAX_BOUNDARIES, MAX_BODY, MAX_CANDIDATES = 250, 500_000, 3000
URL = re.compile(r"""https://[^<>"'\s]+""", re.I)
SLUG = r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}"
UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
KINDS = {"alert": "Job alert", "recruiter": "Recruiter follow-up", "other": "Inbound email"}


class ImportProblem(ValueError):
    """Safe to display; never include values from the email or its filename."""


@dataclass(frozen=True)
class Extract:
    message_key: str | None
    content_sha: str
    header_date: str | None
    links: tuple[tuple[str, str], ...]


def _hash(content):
    return hashlib.sha256(content).hexdigest()


def posting_url(raw):
    """Admit only known *posting routes*. Never resolve wrappers or retain query data."""
    if len(raw) > 3072 or re.search(r"[\s\\\x00-\x1f\x7f]", raw):
        return None
    try:
        p = urlsplit(raw.rstrip(".,;)\u005d}"))
        h, path = p.hostname, p.path.rstrip("/")
        if p.scheme.lower() != "https" or not h or p.username is not None or p.password is not None:
            return None
        if p.port not in (443, None) or "%" in path or ".." in path or "//" in path:
            return None
    except ValueError:
        return None
    if h in {"linkedin.com", "www.linkedin.com", "in.linkedin.com"}:
        m = re.fullmatch(r"/(?:comm/)?jobs/view/(?:[A-Za-z0-9_-]{1,200}-)?([0-9]{5,20})", path)
        if m:
            return "LinkedIn", f"https://www.linkedin.com/jobs/view/{m[1]}/"
    if h in {"www.naukri.com", "naukri.com"} and re.fullmatch(
        r"/job-listings-(?:[A-Za-z0-9-]{1,400}-)?[0-9]{8,20}", path
    ):
        return "Naukri", "https://www.naukri.com" + path
    if h in {"indeed.com", "www.indeed.com", "in.indeed.com", "uk.indeed.com", "ca.indeed.com"}:
        if path == "/viewjob":
            keys = [value for key, value in parse_qsl(p.query, keep_blank_values=True) if key == "jk"]
            if len(keys) == 1 and re.fullmatch(r"[a-fA-F0-9]{16}", keys[0]):
                return "Indeed", f"https://www.indeed.com/viewjob?jk={keys[0].lower()}"
    if h in {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "job-boards.eu.greenhouse.io",
        "boards.eu.greenhouse.io",
    }:
        if re.fullmatch(rf"/{SLUG}/jobs/[0-9]{{1,18}}", path):
            h = "job-boards.eu.greenhouse.io" if ".eu." in h else "job-boards.greenhouse.io"
            return "Greenhouse", "https://" + h + path
    if h in {"jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com"}:
        m = re.fullmatch(rf"(/{SLUG}/{UUID})(?:/apply|/application)?", path)
        if m:
            return ("Ashby" if h == "jobs.ashbyhq.com" else "Lever"), "https://" + h + m[1]
    if re.fullmatch(r"[a-z0-9-]+\.wd[0-9]+\.myworkdayjobs\.com", h) and re.fullmatch(
        rf"(?:/[a-z]{{2}}-[A-Z]{{2}})?/{SLUG}/job/(?:{SLUG}/){{0,3}}{SLUG}", path
    ):
        return "Workday", "https://" + h + path
    if h in {"amazon.jobs", "www.amazon.jobs"} and re.fullmatch(
        rf"/(?:[a-z]{{2}}/)?jobs/[0-9]{{4,18}}(?:/{SLUG})?", path
    ):
        return "Amazon Jobs", "https://www.amazon.jobs" + path
    return None


class Links:
    def __init__(self):
        self.seen = {}
        self.scanned = 0

    def accept(self, raw):
        self.scanned += 1
        if self.scanned > MAX_CANDIDATES:
            raise ImportProblem("Too many link candidates in this message.")
        pair = posting_url(raw)
        if pair:
            self.seen[pair] = None
            if len(self.seen) > MAX_LINKS:
                raise ImportProblem("Too many posting links in one message.")

    def text(self, s):
        for m in URL.finditer(s):
            self.accept(m[0])


class VisibleLinks(HTMLParser):
    """Read visible text and labelled anchors. Ignore images, scripts and hidden elements."""

    void = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
    hidden_tags = {"head", "style", "script", "template", "noscript", "iframe", "svg"}

    def __init__(self, links):
        super().__init__(convert_charrefs=True)
        self.links, self.stack = links, []

    def handle_starttag(self, tag, attrs):
        if tag in self.void:
            return
        if len(self.stack) >= 128:
            raise ImportProblem("HTML nesting exceeds the import limit.")
        a = dict(attrs)
        hidden = bool(
            (self.stack and self.stack[-1][1])
            or tag in self.hidden_tags
            or "hidden" in a
            or (a.get("aria-hidden") or "").lower() == "true"
            or re.search(
                r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\D|$))",
                a.get("style") or "",
                re.I,
            )
        )
        self.stack.append((tag, hidden, (a.get("href") or "") if tag == "a" else ""))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if (self.stack and self.stack[-1][1]) or not data.strip():
            return
        anchor = next((href for tag, _, href in reversed(self.stack) if tag == "a"), "")
        if anchor:
            self.links.accept(anchor)
        else:
            self.links.text(data)


def inspect_message(raw):
    if not raw or len(raw) > MAX_BYTES:
        raise ImportProblem("Message must be between 1 byte and 2 MB.")
    if raw.count(b"\n--") + raw.count(b"\r--") > MAX_BOUNDARIES:
        raise ImportProblem("Too many MIME boundaries.")
    if raw.count(b"\n") > 30000:
        raise ImportProblem("Too many lines in this message.")
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    if not msg.keys():
        raise ImportProblem("Expected an RFC 5322 message with headers.")
    ids = msg.get_all("Message-ID", [])
    key = str(ids[0]).strip() if len(ids) == 1 else ""
    key = _hash(key.encode()) if re.fullmatch(r"<[^<>\s]{1,990}>", key) else None
    links = Links()
    # get_body selects at most one main body per alternative, skips attachments,
    # and does not descend into forwarded message/rfc822 files.
    for kind in ["plain", "html"]:
        part = msg.get_body(preferencelist=(kind,))
        if not part or part.is_attachment() or part.get_filename():
            continue
        content = part.get_payload(decode=True) or b""
        if len(content) > MAX_BODY:
            raise ImportProblem("Decoded body exceeds 500 KB.")
        try:
            text = content.decode(part.get_content_charset() or "utf-8", errors="replace")
        except LookupError:
            text = content.decode("utf-8", errors="replace")
        if kind == "plain":
            links.text(text)
        else:
            parser = VisibleLinks(links)
            parser.feed(text)
            parser.close()
    header_date = None
    try:
        date = parsedate_to_datetime(str(msg.get("Date", "")))
        if date.tzinfo is not None:
            header_date = date.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, TypeError, OverflowError):
        pass
    return Extract(key, _hash(raw), header_date, tuple(links.seen))


def read_file(path):
    if path.suffix.lower() != ".eml" or not path.is_file():
        raise ImportProblem("Choose a regular local .eml file.")
    with path.open("rb") as f:
        return inspect_message(f.read(MAX_BYTES + 1))


def save(conn, message, app=None, kind="alert"):
    if kind not in KINDS:
        raise ImportProblem("Unknown event type.")
    if (
        app is not None
        and not conn.execute("SELECT 1 FROM applications WHERE id=?", (app,)).fetchone()
    ):
        raise ImportProblem("The supplied application ID does not exist.")
    if not message.links and app is None:
        return {
            "signals_added": 0,
            "linked": False,
            "status": "skipped (no direct posting or explicit application)",
        }
    conn.execute("""CREATE TABLE IF NOT EXISTS mail_imports(
        id INTEGER PRIMARY KEY, message_key TEXT UNIQUE, content_sha TEXT UNIQUE NOT NULL,
        app INTEGER REFERENCES applications(id), imported TEXT NOT NULL)""")
    row = conn.execute(
        "SELECT id,app FROM mail_imports WHERE message_key=? OR content_sha=?",
        (message.message_key, message.content_sha),
    ).fetchone()
    if row and app is not None and row["app"] not in (None, app):
        raise ImportProblem("This email is already linked to a different application.")
    if row:
        receipt, old_app = row["id"], row["app"]
    else:
        receipt = conn.execute(
            "INSERT INTO mail_imports(message_key,content_sha,imported) VALUES (?,?,?)",
            (message.message_key, message.content_sha, store.now()),
        ).lastrowid
        old_app = None
    count = 0
    if not row:
        for portal, url in message.links:
            count += leads.add_signal(
                conn,
                kind="other",
                title=f"{portal} posting from an email",
                url=url,
                source="Owner-imported email",
            )
    linked = app is not None and old_app is None
    if linked:
        conn.execute("UPDATE mail_imports SET app=? WHERE id=?", (app, receipt))
        detail = "Linked manually from a local email export."
        if message.header_date:
            detail += f" Email header date (unverified): {message.header_date}."
        tracker.log(conn, app, KINDS[kind] + " linked", detail)
    return {
        "signals_added": count,
        "linked": linked,
        "status": "already imported" if row else "imported",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--save", action="store_true", help="save research signals in local SQLite"
    )
    actions.add_argument("--dry-run", action="store_true", help="preview without writing (default)")
    parser.add_argument("--db", type=Path, default=config.DB_PATH)
    parser.add_argument(
        "--application-id", type=int, help="manually link a single email to this application"
    )
    parser.add_argument(
        "--kind", choices=KINDS, default="alert", help="type of manually linked history entry"
    )
    args = parser.parse_args(argv)
    try:
        if len(args.files) > MAX_FILES or (
            args.application_id is not None and len(args.files) != 1
        ):
            raise ImportProblem(
                "Choose at most 20 files, or exactly one for explicit application linkage."
            )
        messages = [read_file(path) for path in args.files]
        if not args.save:
            for i, m in enumerate(messages, 1):
                print(f"Message {i}: {len(m.links)} direct posting links. No data saved.")
                for portal, url in m.links:
                    print(f"  {portal}  {url}")
            if args.application_id is not None:
                print(
                    f"Would link a {KINDS[args.kind].lower()} to application {args.application_id} on save."
                )
            return 0
        with tracker.session(write=True, db_path=args.db) as conn:
            results = [save(conn, m, args.application_id, args.kind) for m in messages]
        for i, r in enumerate(results, 1):
            print(
                f"Message {i}: {r['status']}. New research links {r['signals_added']}. "
                f"Application history entry added: {r['linked']}."
            )
    except ImportProblem as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (ValueError, OSError, RecursionError, MessageError, sqlite3.Error):
        print("Could not import the selected export. Check the file and database.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
