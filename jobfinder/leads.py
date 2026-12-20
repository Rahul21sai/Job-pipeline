"""Private research queue. A company mention, funding article or social link is not a job."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import escape
import io
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree as ET
import zipfile
import zlib

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from .workspace_ui import workspace
from . import config, outreach, store
from .source_catalog import discovery_sources

router = APIRouter()
router.include_router(outreach.router)
FEEDS = {"Entrackr": "https://entrackr.com/rss", "Inc42": "https://inc42.com/feed/"}
FUNDING = re.compile(
    r"\b(funding|fundraise|raises?|raised|series [a-k]|seed round|pre-seed)\b", re.I
)
SIGNALS = ("funding", "social", "agency", "company", "opening", "other")
MAX_CSV = 4_000_000


def prepare(conn):
    # Individual statements preserve the caller's transaction.
    conn.execute("""CREATE TABLE IF NOT EXISTS research_employers(
      id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT UNIQUE NOT NULL, link TEXT NOT NULL DEFAULT '',
      aliases TEXT NOT NULL DEFAULT '', provenance TEXT NOT NULL DEFAULT '', categories TEXT NOT NULL DEFAULT '')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS research_signals(
      id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
      company TEXT NOT NULL DEFAULT '', source TEXT NOT NULL, published TEXT, first_seen TEXT NOT NULL,
      reviewed INTEGER NOT NULL DEFAULT 0)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS research_signal_sources(
      signal_id INTEGER NOT NULL REFERENCES research_signals(id) ON DELETE CASCADE, source TEXT NOT NULL,
      first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, PRIMARY KEY(signal_id, source))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS research_catalog_links(
      signal_id INTEGER NOT NULL REFERENCES research_signals(id), catalog_id TEXT NOT NULL,
      company TEXT NOT NULL, title TEXT NOT NULL, linked_at TEXT NOT NULL,
      PRIMARY KEY(signal_id, catalog_id))""")


def clean_url(raw: str) -> str:
    try:
        p = urlsplit((raw or "").strip())
        if p.scheme.lower() not in ("https", "http") or not p.hostname or p.username or p.password:
            return ""
        if re.search(r"[\s\\\x00-\x1f]", p.netloc) or len(raw) > 3000:
            return ""
        # Preserve identity parameters (e.g. jobId), discard sharing and referral tokens.
        omit = {
            "fbclid",
            "gclid",
            "mcp_token",
            "token",
            "si",
            "source",
            "ref",
            "usp",
            "trackingid",
            "trk",
            "r",
        }
        q = [
            (k, v)
            for k, v in parse_qsl(p.query)
            if not k.lower().startswith("utm_") and k.lower() not in omit
        ]
        return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or "/", urlencode(q), ""))
    except (ValueError, TypeError):
        return ""


def _union(a, b):
    return "|".join(
        dict.fromkeys(x.strip() for t in (a or "", b or "") for x in t.split("|") if x.strip())
    )


def import_batch(conn, payload: bytes):
    """Opening snapshots enter the research queue pending a fresh employer check."""
    if len(payload) > MAX_CSV:
        raise ValueError("CSV exceeds the 4 MB import limit.")
    try:
        reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
        if not {"title", "official_url", "company", "source_seen_at"}.issubset(
            reader.fieldnames or ()
        ):
            return import_companies(conn, payload)
        from .private_pack import opening_rows, parse_openings

        return opening_rows(conn, parse_openings(payload))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError("Could not read the UTF-8 CSV.") from exc


def import_companies(conn, payload: bytes):
    if len(payload) > MAX_CSV:
        raise ValueError("CSV exceeds the 4 MB import limit.")
    try:
        reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
        if not reader.fieldnames or "company" not in reader.fieldnames:
            raise ValueError("Expected a UTF-8 CSV with a company column.")
        rows = list(reader)
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError("Could not read the UTF-8 CSV.") from exc
    if len(rows) > 12000:
        raise ValueError("Split the CSV into batches of at most 12,000 rows.")
    prepare(conn)
    counts = {"added": 0, "existing": 0, "skipped": 0}
    for row in rows:
        name = " ".join((row.get("company") or "").split())
        if not name or len(name) > 200 or "@" in name or name[0] in "=+-@":
            counts["skipped"] += 1
            continue
        key = name.casefold()
        old = conn.execute("SELECT * FROM research_employers WHERE name_key=?", (key,)).fetchone()
        url = clean_url(row.get("lead_url") or "")
        extra = [
            str(row.get(k) or "")[:4000] for k in ("aliases", "source_ids", "source_categories")
        ]
        if old:
            conn.execute(
                "UPDATE research_employers SET link=?,aliases=?,provenance=?,categories=? WHERE id=?",
                (
                    old["link"] or url,
                    *[
                        _union(old[k], v)
                        for k, v in zip(("aliases", "provenance", "categories"), extra)
                    ],
                    old["id"],
                ),
            )
            counts["existing"] += 1
        else:
            conn.execute(
                "INSERT INTO research_employers(name_key,name,link,aliases,provenance,categories) VALUES(?,?,?,?,?,?)",
                (key, name, url, *extra),
            )
            counts["added"] += 1
    return counts


def add_signal(conn, *, kind, title, url, company="", source="Saved by you", published=None):
    url = clean_url(url)
    if not url or not title.strip() or kind not in SIGNALS:
        raise ValueError("Provide a title, a web link and a recognised category.")
    prepare(conn)
    seen = store.now()
    added = conn.execute(
        """INSERT INTO research_signals(kind,title,url,company,source,published,first_seen)
      VALUES (?,?,?,?,?,?,?) ON CONFLICT(url) DO NOTHING""",
        (kind, title.strip()[:420], url, company.strip()[:200], source, published, seen),
    ).rowcount
    if not added:
        # A pre-upgrade row knows its first channel, even if it has no observation history.
        conn.execute("""
            INSERT OR IGNORE INTO research_signal_sources(signal_id,source,first_seen,last_seen)
            SELECT id,source,first_seen,first_seen FROM research_signals WHERE url=?
        """, (url,))
    conn.execute("""
        INSERT INTO research_signal_sources(signal_id,source,first_seen,last_seen)
        SELECT id,?,?,? FROM research_signals WHERE url=?
        ON CONFLICT(signal_id,source) DO UPDATE SET
            last_seen=excluded.last_seen WHERE last_seen<excluded.last_seen
    """, (source, seen, seen, url))
    return added


def fetch_feed(url):
    import requests

    with requests.get(
        url,
        headers={
            "User-Agent": config.USER_AGENT,
            "Accept-Encoding": "identity",
            "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.5",
        },
        timeout=(6, 18),
        stream=True,
    ) as r:
        r.raise_for_status()
        buf = bytearray()
        for chunk in r.iter_content(32768):
            buf.extend(chunk)
            if len(buf) > 3_000_000:
                raise ValueError("feed exceeded size limit")
        return bytes(buf)


def sync_funding(conn, *, fetch=fetch_feed, now=None):
    now = now or datetime.now(timezone.utc)
    results = {}
    for source, url in FEEDS.items():
        try:
            root = ET.fromstring(fetch(url))
            if root.tag != "rss" or root.find("channel") is None:
                raise ValueError("unexpected feed format")
            added = recent = undated = 0
            for item in root.findall("./channel/item"):
                title = item.findtext("title") or ""
                if not FUNDING.search(title):
                    continue
                try:
                    date = parsedate_to_datetime(item.findtext("pubDate") or "")
                    if date.tzinfo is None:
                        raise ValueError()
                except (ValueError, TypeError, OverflowError):
                    undated += 1
                    continue
                if not now - timedelta(days=7) <= date <= now:
                    continue
                link = clean_url(item.findtext("link") or "")
                if not link:
                    continue
                recent += 1
                added += add_signal(
                    conn,
                    kind="funding",
                    title=title,
                    url=link,
                    source=source,
                    published=date.date().isoformat(),
                )
            results[source] = {
                "status": "ok",
                "added": added,
                "matched": recent,
                "undated": undated,
            }
        except Exception as exc:  # one inaccessible publisher shouldn't hide the other
            results[source] = {"status": "error", "reason": type(exc).__name__}
    return results


class Signal(BaseModel):
    title: str = Field(max_length=420)
    url: str = Field(max_length=3000)
    kind: str = "social"
    company: str = Field(default="", max_length=200)


@router.get("/leads", response_class=HTMLResponse)
def page():
    template = workspace((Path(__file__).with_name("ui") / "leads.html").read_text(encoding="utf-8"), "leads")
    groups: dict[str, list[str]] = {}
    for source in discovery_sources():
        url = clean_url(source["url"])
        if not url.startswith("https://"):
            continue
        groups.setdefault(source["kind"], []).append(
            f'<li class="item"><a href="{escape(url)}" target="_blank" '
            f'rel="noopener noreferrer">{escape(source["name"])}</a>'
            f"<small>{escape(source['how_to_use'])}</small></li>"
        )
    catalog = "".join(
        f'<details class="source-group"><summary>{escape(kind)}</summary>'
        f"<ul>{''.join(items)}</ul></details>"
        for kind, items in groups.items()
    )
    return template.replace("<!-- discovery sources -->", catalog, 1)


@router.get("/api/research/sources")
def research_sources():
    return {"sources": discovery_sources()}


@router.get("/api/research")
def research(q: str = "", offset: int = 0, signal_offset: int = 0):
    with store.session() as conn:
        prepare(conn)
        needle = "%" + q[:200].replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        clause = "WHERE name LIKE ? ESCAPE '!' OR aliases LIKE ? ESCAPE '!' OR categories LIKE ? ESCAPE '!'"
        args = (needle,) * 3
        count = conn.execute("SELECT COUNT(*) FROM research_employers " + clause, args).fetchone()[
            0
        ]
        rows = conn.execute(
            "SELECT * FROM research_employers " + clause + " ORDER BY name_key LIMIT 40 OFFSET ?",
            (*args, max(0, offset)),
        )
        signals = conn.execute(
            "SELECT * FROM research_signals ORDER BY reviewed, first_seen DESC,id DESC LIMIT 100 OFFSET ?",
            (min(2**63 - 1, max(0, signal_offset)),),
        ).fetchall()
        has_runs = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workbench_runs'"
        ).fetchone()
        last_run = (
            conn.execute("SELECT * FROM workbench_runs ORDER BY id DESC LIMIT 1").fetchone()
            if has_runs
            else None
        )
        from .private_pack import evidence_for

        opening_proofs = evidence_for(conn, signals)
        linked = {}
        observations = {}
        if signals:
            ids = [signal["id"] for signal in signals]
            marks = ",".join("?" for _ in ids)
            for row in conn.execute(
                "SELECT signal_id,source,first_seen,last_seen FROM research_signal_sources "
                f"WHERE signal_id IN ({marks}) ORDER BY first_seen,source", ids,
            ):
                observation = dict(row)
                observations.setdefault(observation.pop("signal_id"), []).append(observation)
            for row in conn.execute(
                f"SELECT * FROM research_catalog_links WHERE signal_id IN ({marks}) ORDER BY linked_at",
                ids,
            ):
                linked.setdefault(row["signal_id"], []).append(dict(row))
        items = [
            dict(x, openings=opening_proofs.get(x["id"], []),
                 observations=observations.get(x["id"]) or [
                     {"source": x["source"], "first_seen": x["first_seen"], "last_seen": x["first_seen"]}],
                 employer_url=(_posting(x["url"]) or ("",))[0],
                 catalog_links=linked.get(x["id"], []))
            for x in signals
        ]
        return {
            "last_run": dict(last_run) if last_run else None,
            "companies": [dict(x) for x in rows],
            "count": count,
            "signals": items,
            "signal_count": conn.execute("SELECT count(*) FROM research_signals").fetchone()[0],
        }


async def local_action(request):
    # A custom header keeps unrelated sites from posting forms to this local tool.
    if all(request.headers.get(name) != "local" for name in ("x-roletrail", "x-req-radar")):
        raise HTTPException(403, "Use the Research inbox on this device.")


@router.post("/api/research/import")
async def upload(request: Request):
    await local_action(request)
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_CSV:
            raise HTTPException(413, "File exceeds 4 MB.")
    try:
        with store.session() as conn:
            return import_batch(conn, data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/research/import-pack")
async def upload_pack(request: Request, commit: bool = False):
    from . import private_pack

    await local_action(request)
    try:
        with TemporaryDirectory(prefix="roletrail-import-") as folder:
            path = Path(folder) / "pack.zip"
            size = 0
            with path.open("wb") as handle:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > private_pack.MAX_ARCHIVE:
                        raise HTTPException(413, "The ZIP exceeds 256 MiB.")
                    handle.write(chunk)
            return await run_in_threadpool(private_pack.import_pack, path, commit=commit)
    except private_pack.PackError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (
        OSError,
        ValueError,
        EOFError,
        RuntimeError,
        sqlite3.DatabaseError,
        zipfile.BadZipFile,
        zlib.error,
    ) as exc:
        raise HTTPException(422, "Could not read the ZIP or the local database.") from exc


@router.post("/api/research/signals")
async def save_signal(signal: Signal, request: Request):
    await local_action(request)
    try:
        with store.session() as conn:
            return {"added": bool(add_signal(conn, **signal.model_dump()))}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class ReviewedOpening(BaseModel):
    url: str = Field(max_length=3000)
    company: str = Field(max_length=200)
    title: str = Field(max_length=420)
    location: str = Field(max_length=1200)
    requirements: str = Field(default="", max_length=3000)
    confirmed: StrictBool


def _posting(raw):
    """Return a safe URL and a board-scoped ID only for specific employer postings."""
    from .mail_import import posting_url

    link = posting_url(raw or "")
    if not link:
        return None
    platform, url = link
    parts = urlsplit(url)
    path = parts.path.strip("/").split("/")
    if platform in {"Ashby", "Lever", "Greenhouse"}:
        pid = path[-1].lower()
        return url.rsplit("/", 1)[0] + "/" + pid, platform.lower() + ":" + path[0].lower(), pid
    if platform == "Amazon Jobs":
        pid = path[path.index("jobs") + 1]
        return url, "amazon", pid
    if platform == "Workday":
        from .discover import workday

        # A generic Workday /job/path alone is insufficient. Require an ID
        # component containing a number, independent of locale and location.
        pid = path[-1].rsplit("_", 1)[-1]
        if re.fullmatch(r"[a-zA-Z-]{0,10}\d[a-zA-Z0-9-]{1,70}", pid):
            tenant, shard, *_ = parts.hostname.split(".")
            # posting_url already validated /[locale/]site/job/... . The same
            # requisition number may be used by separate employers on one host.
            site = path[1] if re.fullmatch(r"[a-z]{2}-[A-Z]{2}", path[0]) else path[0]
            shared = workday._SHARED_SITES.get(tenant)
            if shared is not None:
                approved = shared.get((shard, site))
                return (url, approved[1], pid) if approved else None
            return url, "workday:" + tenant, pid
    return None


def _existing_opening(conn, scope, pid, company, title):
    """Resolve only hard matches. In particular, do not match on display fields."""
    from .catalog import _catalog_id
    from .discover.base import employer_identity

    fingerprint = employer_identity(scope, "", pid)
    candidates = conn.execute("""
        SELECT fingerprint, company, title, url, NULL AS imported_id FROM jobs
         WHERE fingerprint NOT LIKE 'historical:%' AND (fingerprint=? OR instr(lower(url), ?))
        UNION ALL
        SELECT fingerprint, company, title, url, NULL FROM market_catalog
         WHERE fingerprint=? OR instr(lower(url), ?)
        UNION ALL
        SELECT 'import:' || e.signal_id || ':' || e.role_key, e.company, e.title, s.url, e.posting_id
          FROM private_opening_evidence e JOIN research_signals s ON s.id=e.signal_id
         WHERE instr(lower(s.url), ?)
    """, (fingerprint, pid.lower(), fingerprint, pid.lower(), pid.lower())).fetchall()
    matches = set()
    conflict = "Conflicting posting details. Check the employer and posting ID in All jobs first."
    for existing, employer, role, url, imported_id in candidates:
        parsed = _posting(url)
        same_link = parsed and parsed[1:] == (scope, pid)
        if not same_link and existing != fingerprint:
            continue
        if (not same_link or employer.casefold() != company.casefold()
                or role.casefold() != title.casefold()
                or (imported_id and imported_id.lower() != pid.lower())):
            raise HTTPException(409, conflict)
        matches.add(_catalog_id(existing))
    if len(matches) > 1:
        raise HTTPException(409, conflict)
    return next(iter(matches), None)


def _record_opening(item, opening):
    from . import private_pack

    posting = _posting(opening.url.strip())
    if not posting:
        raise HTTPException(422, "Use a public Greenhouse, Lever, Ashby, Workday or Amazon Jobs posting with an ID.")
    url, scope, pid = posting
    observed = store.now()
    record = {
        "official_url": url,
        "source_seen_at": observed,
        "posting_id": pid,
        "company": opening.company,
        "title": opening.title,
        "location": opening.location,
        "requirements": opening.requirements,
        "eligibility_review": f"Saved from research lead #{item}. Check current availability and eligibility.",
    }
    try:
        _, key, company, title, _, location, _, _ = private_pack.opening_line(record)
    except ValueError:
        raise HTTPException(422, "Check the employer name, title and posting details.") from None
    if not location or company[0] in "=+-@" or location[0] in "=+-@":
        raise HTTPException(422, "Enter a valid employer and the location shown on the posting.")

    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        private_pack.prepare(conn)
        signal = conn.execute("SELECT url FROM research_signals WHERE id=?", (item,)).fetchone()
        if not signal:
            raise HTTPException(404, "This research lead is unavailable.")
        prior_posting = _posting(signal["url"])
        if prior_posting and prior_posting[1:] != posting[1:]:
            raise HTTPException(409, "This lead already identifies a different posting. Save a separate lead.")
        catalog_id = _existing_opening(conn, scope, pid, company, title)
        added = catalog_id is None
        if added:
            # Only use opening_rows for new records. A manual replay must not
            # overwrite newer imported evidence, bookmarks or application history.
            existing_note = conn.execute("SELECT id FROM research_signals WHERE url=?", (url,)).fetchone()
            result = private_pack.opening_rows(conn, [(1, record)])
            if result["added"] != 1:
                raise HTTPException(409, "Review the existing posting in All jobs.")
            target = conn.execute("SELECT id FROM research_signals WHERE url=?", (url,)).fetchone()
            catalog_id = f"import:{target[0]}:{key}"
            if not existing_note:
                # The new supporting record should not return as a second pending lead.
                conn.execute("UPDATE research_signals SET reviewed=1 WHERE id=?", (target[0],))
        conn.execute("""
            INSERT INTO research_catalog_links(signal_id, catalog_id, company, title, linked_at)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT(signal_id, catalog_id) DO NOTHING
        """, (item, catalog_id, company, title, observed))
        conn.execute("UPDATE research_signals SET reviewed=1 WHERE id=?", (item,))
    return {"added": added, "catalog_id": catalog_id}


@router.post("/api/research/signals/{item}/opening")
async def save_opening(item: int, opening: ReviewedOpening, request: Request):
    await local_action(request)
    if not 0 < item < 2**63:
        raise HTTPException(404, "This research lead is unavailable.")
    if not opening.confirmed:
        raise HTTPException(422, "Confirm that you reviewed the employer posting.")
    return await run_in_threadpool(_record_opening, item, opening)


@router.post("/api/research/review/{item}")
async def review(item: int, request: Request):
    await local_action(request)
    with store.session() as conn:
        prepare(conn)
        if not conn.execute("UPDATE research_signals SET reviewed=1 WHERE id=?", (item,)).rowcount:
            raise HTTPException(404, "No such research note.")
    return {"reviewed": True}


def main(argv=None):
    import json

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, help="Local SQLite database (defaults to RoleTrail)")
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser(
        "funding", help="Read the two publisher feeds for funding headlines from the last 7 days"
    )
    sub.add_parser("import").add_argument("csv", type=Path)
    args = p.parse_args(argv)
    with store.session(args.db) as conn:
        results = (
            sync_funding(conn)
            if args.action == "funding"
            else import_batch(conn, args.csv.read_bytes())
        )
    print(json.dumps(results, indent=2))
    return int(any(isinstance(v, dict) and v.get("status") == "error" for v in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
