"""Compare captured employers without polling, sending, or changing a schedule."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse

from . import catalog, market, store, watch
from .discover.base import employer_identity
from .hosted_access import is_hosted, require_owner
from .vacancy_identity import company_key
from .workspace_ui import workspace


router = APIRouter(dependencies=[Depends(require_owner)])
_UI = Path(__file__).with_name("ui")
_INDIA = {"india", "remote_india", "remote_worldwide"}


@router.get("/compare", response_class=HTMLResponse)
def page():
    def asset(extension):
        return (_UI / f"compare.{extension}").read_text(encoding="utf-8")

    return workspace(asset("html").replace("/* STYLE */", asset("css"))
                     .replace("/* SCRIPT */", asset("js")), "compare")


def _registry():
    if is_hosted():
        return {}
    try:
        return watch.boards()
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


@router.get("/api/compare/search")
def choices(q: str = Query("", max_length=150)):
    """Search only names and role titles. Avoid transferring private job descriptions."""
    terms = company_key(q).split()
    registry = _registry()
    names = {}
    titles = defaultdict(set)
    with store.session() as conn:
        tables = _tables(conn)
        queries = ["SELECT company,title FROM jobs WHERE fingerprint NOT LIKE 'historical:%'",
                   "SELECT company,title FROM market_catalog"]
        if "private_opening_evidence" in tables:
            queries.append("SELECT company,title FROM private_opening_evidence")
        if "research_employers" in tables:
            queries.append("SELECT name,'' FROM research_employers")
        if "research_signals" in tables:
            queries.append("SELECT company,'' FROM research_signals WHERE kind='funding'")
        for name, title in conn.execute(" UNION ".join(queries)):
            key = company_key(name)
            if key:
                names.setdefault(key, name)
                if title and all(t in key or t in title.casefold() for t in terms):
                    titles[key].add(title)
    known = {company_key(name) for name in registry.values()}
    for name in registry.values():
        names.setdefault(company_key(name), name)
    keys = [key for key in names if titles[key] or all(t in key for t in terms)]
    keys.sort(key=lambda k: (not k.startswith(company_key(q)), -len(titles[k]), k))
    return {"total": len(keys), "choices": [
        {"name": names[k], "titles": len(titles[k]), "board": k in known,
         "example": min(titles[k], default="") if terms else ""} for k in keys[:24]
    ]}


def _observations(selected, now):
    """Read one consistent local snapshot for all selected employers."""
    boards, live = defaultdict(list), set()
    if is_hosted() or not watch.STATE.is_file():
        return boards, live
    try:
        with closing(sqlite3.connect(watch.STATE.resolve().as_uri() + "?mode=ro",
                                     timeout=0.25, uri=True)) as db:
            db.execute("BEGIN")
            if "monitor_sources" not in _tables(db):
                return boards, live
            for board, name, interval, failures, last in db.execute("""
                    SELECT s.board,s.company,s.seconds,s.failures,b.last_ok
                    FROM monitor_sources s LEFT JOIN priority_boards b USING(board)
                    WHERE s.enabled=1"""):
                key = company_key(name)
                if key not in selected:
                    continue
                current = bool(last and 0 <= now - last <= interval * 2 and not failures)
                boards[key].append({"board": board, "last_ok": last if last and last <= now else None,
                                    "current": current, "failed": bool(failures)})
                if current:
                    for ident, url in db.execute("""
                        SELECT ident,url FROM priority_posts
                        WHERE board=? AND live=1 AND (deadline IS NULL OR deadline>?)""", (board, now)):
                        fp = employer_identity(board, "", ident[3:]) if ident.startswith("id:") else (
                            employer_identity("", url))
                        if fp:
                            live.add((board, fp))
    except (sqlite3.Error, OSError):
        # Never conflate an unreadable independent monitor with a successful empty poll.
        return {}, set()
    return boards, live


def _context(conn, selected):
    contacts = Counter()
    news = defaultdict(list)
    tables = _tables(conn)
    if "relationship_contacts" in tables:
        for company, count in conn.execute("""SELECT company,count(*) FROM relationship_contacts
                WHERE stage!='Closed' GROUP BY company"""):
            contacts[company_key(company)] += count
    if "research_signals" in tables:
        for company, title, published, url in conn.execute("""SELECT company,title,published,url
                FROM research_signals WHERE kind='funding' AND company!=''
                ORDER BY published DESC,first_seen DESC"""):
            key = company_key(company)
            if key in selected and len(news[key]) < 2 and market.public_link(url):
                news[key].append({"title": title, "date": catalog._optional_date(published), "url": url})
    return contacts, news


def _column(conn, name, submitted, profile, now, evidence, sources, live):
    roles = []
    profile_key = catalog._profile_key(profile, now)
    for row in catalog._rows(conn, name):
        if (catalog._status(row, now.timestamp()) != "captured"
                or not submitted.isdisjoint(row["alias_ids"]) or row["identity_review"]
                or market.segment(row)["source_kind"] != "official"):
            continue
        digest = catalog._digest(row)
        fit = catalog._cached(catalog._PROFILE_MATCHES, (digest, profile_key),
                              lambda: catalog._personalize(row, profile, now))
        info = catalog._cached(catalog._PRESENTATIONS, digest, lambda: catalog._presentation(row))
        if not info["url"]:
            continue
        matched = catalog._profile_fit(fit, "captured") == "matches"
        india = matched and info["market"] in _INDIA
        # Include today and six preceding calendar dates, even for date-only records.
        recent = (now - timedelta(days=6)).date().isoformat() <= info["first_seen"][:10] <= now.date().isoformat()
        roles.append({
            "id": info["id"], "title": info["title"], "location": info["location"],
            "url": info["url"], "pay": info["pay"], "matched": matched, "india": india,
            "seen": info["first_seen"], "recent": recent, "board": row["source"],
            "confirmed": (row["source"], info["id"]) in live,
        })
    roles.sort(key=lambda r: (r["india"], r["matched"], r["confirmed"], r["seen"]), reverse=True)
    matches = [r for r in roles if r["matched"]]
    boards = {s["board"] for s in sources if s["current"]}
    complete = bool(sources) and all(s["current"] for s in sources) and all(
        r["board"] in boards for r in matches)
    # The count concerns already captured profile matches, never a claim about the entire board.
    active = sum(r["confirmed"] for r in matches) if complete else None
    proof = market.segment({"company": name}, evidence=evidence)["proofs"]
    return {
        "name": name, "proof": proof, "roles": roles[:4], "counts": {
            "captured": len(roles), "matches": len(matches), "india": sum(r["india"] for r in matches),
            "recent": sum(r["recent"] for r in matches), "confirmed": active,
        },
        "last_ok": max((s["last_ok"] for s in sources if s["last_ok"]), default=None),
        "failed": any(s["failed"] for s in sources),
        "pay": next((r for r in matches if r["pay"]), None),
    }


@router.get("/api/compare")
def compare(company: list[str] = Query(default=[])):
    if len(company) > 4 or any(not name.strip() or len(name) > 256 for name in company):
        raise HTTPException(422, "Select up to four employers.")
    selected = {company_key(name): name.strip() for name in company}
    now = datetime.now(timezone.utc)
    profile, evidence, registry = catalog._profile(), market.load_evidence(), _registry()
    snapshots, live = _observations(selected, int(now.timestamp()))
    items = []
    with store.session() as conn:
        conn.execute("BEGIN")
        submitted = catalog._submitted(conn)
        contacts, news = _context(conn, selected)
        for key, name in selected.items():
            column = _column(conn, name, submitted, profile, now, evidence, snapshots.get(key, []), live)
            items.append({**column, "contacts": contacts[key], "funding": news[key],
                          "boards": [b for b, n in registry.items() if company_key(n) == key]})
    return {"items": items, "hosted": is_hosted()}
