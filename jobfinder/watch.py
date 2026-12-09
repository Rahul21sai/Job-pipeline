"""Check a short, explicitly selected list of public employer boards for new openings."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urldefrag

from . import config, eligibility, market, notify
from .discover import ats_boards, board_registry

DAY = 86_400
MIN_INTERVAL = 15 * 60
MAX_BOARDS = 5
MAX_SEND = 5
STATE = config.DATA_DIR / "priority-watch.db"


class WatchError(Exception):
    pass


class Limited(WatchError):
    def __init__(self, retry_after):
        super().__init__("rate limit from the board")
        self.retry_after = retry_after


def _stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _time(value):
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return int(t.timestamp()) if t.tzinfo is not None else None
    except (ValueError, OSError, OverflowError):
        return None


def _pause(value, now):
    if value and re.fullmatch(r"[0-9]{1,10}", str(value).strip()):
        return int(value)
    try:
        return max(0, int(parsedate_to_datetime(value).timestamp()) - now)
    except (ValueError, TypeError, OSError, OverflowError):
        return 3600


def boards(path=board_registry.DEFAULT_PATH):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        f"{r['ats']}:{r['slug']}": r["company"]
        for r in raw["verified"]
        if r.get("ats") in board_registry.PLATFORMS
        and r.get("company")
        and re.fullmatch(r"[\w.-]+", r.get("slug", ""), re.ASCII)
    }


def _get(url):
    import requests

    response = requests.get(
        url,
        headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
        timeout=config.DISCOVER_TIMEOUT,
        allow_redirects=False,
    )
    if response.status_code == 429:
        raise Limited(response.headers.get("Retry-After"))
    if response.status_code != 200:
        raise WatchError(f"board returned HTTP {response.status_code}")
    return response.json()


def snapshot(board, get=_get, sleep=time.sleep):
    kind, token = board.split(":")
    if kind == "lever":
        # Explicit pagination: an abbreviated first page must not close jobs on
        # the next page. Fail the whole snapshot on unstable or truncated data.
        rows, seen_pages = [], set()
        for page in range(50):
            url = ats_boards.LEVER_URL.format(token=token)
            batch = get(f"{url}&limit=100&skip={page * 100}")
            if not isinstance(batch, list):
                raise WatchError("unrecognized Lever response")
            rows.extend(batch)
            if len(batch) < 100:
                break
            key = json.dumps(batch, sort_keys=True)
            if key in seen_pages:
                raise WatchError("Lever pagination repeated a page")
            seen_pages.add(key)
            sleep(0.3)
        else:
            raise WatchError("board exceeds the watch pagination limit")
    else:
        url = {"greenhouse": ats_boards.GREENHOUSE_URL, "ashby": ats_boards.ASHBY_URL}[kind]
        payload = get(url.format(token=token))
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise WatchError("unrecognized board response")
        rows = payload["jobs"]
        if (payload.get("meta") or {}).get("total", len(rows)) != len(rows):
            raise WatchError("partial board response")

    out = {}
    for row in rows:
        if not isinstance(row, dict):
            raise WatchError("invalid listing in snapshot")
        if row.get("isListed") is False or row.get("status") in ("closed", "archived"):
            continue
        if kind == "greenhouse":
            title, url = row.get("title"), row.get("absolute_url")
            loc = (row.get("location") or {}).get("name", "")
            pub, deadline = row.get("first_published"), row.get("application_deadline")
        elif kind == "lever":
            title, url = row.get("text"), row.get("hostedUrl")
            loc = (row.get("categories") or {}).get("location", "")
            pub, deadline = None, None  # createdAt, when present, is not publication.
        else:
            title, url = row.get("title"), row.get("jobUrl")
            loc, pub, deadline = row.get("location", ""), row.get("publishedAt"), None
        if not isinstance(title, str) or not title.strip() or not market.public_link(url):
            raise WatchError("listing missing its title or public job URL")
        if row.get("workplaceType") or row.get("isRemote") is True:
            loc = f"{loc} {row.get('workplaceType') or 'Remote'}".strip()
        ident = (
            "id:" + str(row["id"])
            if row.get("id") not in (None, "")
            else "url:" + urldefrag(url).url
        )
        if ident in out:
            raise WatchError("duplicate ID in board snapshot")
        out[ident] = (title, loc, url, _time(pub), _time(deadline))
    return out


def _target(title):
    level = eligibility.title_level(title)
    words = re.sub(r"[^a-z0-9]+", " ", title.casefold())
    words = re.sub(r"\b(sde|swe)([12])\b", r"\1 \2", words)
    if level is not None and level > 2:
        return False
    if eligibility.is_qa_title(title) or re.search(
        r"\b(intern|support|manager|sales|contract|release engineer|automation engineer|automation platform)\b",
        words,
    ):
        return False
    return bool(
        re.search(
            r"\b(sde|swe|software|backend|frontend|full ?stack|"
            r"machine learning|deep learning|ai|ml|llm|agentic)\b",
            words,
        )
        and re.search(r"\b(engineer|developer|scientist|sde|swe)\b", words)
    )


def _init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS priority_boards(
          board TEXT PRIMARY KEY, last_ok INTEGER, next_poll INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS priority_limits(platform TEXT PRIMARY KEY, until_at INTEGER);
        CREATE TABLE IF NOT EXISTS priority_posts(
          board TEXT, ident TEXT, title TEXT, location TEXT, url TEXT,
          first_seen INTEGER, published INTEGER, deadline INTEGER, live INTEGER, state TEXT,
          PRIMARY KEY(board,ident));
    """)


def _scan(db, board, company, now, interval, fetch, send, undated, deliver, evidence):
    platform = board.partition(":")[0]
    # Persist the claim before I/O, so overlapping scheduler invocations skip.
    db.execute("BEGIN IMMEDIATE")
    prev = db.execute("SELECT * FROM priority_boards WHERE board=?", (board,)).fetchone()
    limited = db.execute(
        "SELECT until_at FROM priority_limits WHERE platform=?", (platform,)
    ).fetchone()
    until = max(prev["next_poll"] if prev else 0, limited[0] if limited else 0)
    if until > now:
        db.commit()
        return [f"{board} next check {_stamp(until)}"]
    db.execute(
        """INSERT INTO priority_boards VALUES (?,NULL,?)
                  ON CONFLICT(board) DO UPDATE SET next_poll=excluded.next_poll""",
        (board, now + interval),
    )
    db.commit()
    try:
        rows = fetch(board)
    except Limited as exc:
        with db:
            db.execute(
                """INSERT INTO priority_limits VALUES (?,?) ON CONFLICT(platform)
                          DO UPDATE SET until_at=max(until_at,excluded.until_at)""",
                (platform, now + max(interval, _pause(exc.retry_after, now))),
            )
        raise WatchError(f"{board} rate limited. Cooldown saved.") from None
    except Exception as exc:
        raise WatchError(
            f"{board} check failed ({type(exc).__name__}). Prior snapshot kept."
        ) from None
    previous = prev["last_ok"] if prev else None
    baseline = previous is None or now - previous > max(DAY, 2 * interval)
    with db:
        db.execute("UPDATE priority_posts SET live=0 WHERE board=?", (board,))
        for ident, (title, loc, url, pub, end) in rows.items():
            live = int(end is None or end > now)
            state = (
                "baseline"
                if baseline
                else (
                    "held"
                    if not _target(title) or not live
                    else "undated"
                    if pub is None
                    else "ready"
                    if max(previous, now - DAY) <= pub <= now
                    else "backfill"
                )
            )
            db.execute(
                """INSERT INTO priority_posts VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(board,ident) DO UPDATE SET title=excluded.title,
                location=excluded.location,url=excluded.url,deadline=excluded.deadline,
                published=excluded.published,live=excluded.live""",
                (board, ident, title, loc, url, now, pub, end, live, state),
            )
        # A disappeared or expired ID cannot return as a fresh alert later.
        db.execute(
            """UPDATE priority_posts SET state='held' WHERE board=? AND
            state IN ('ready','undated') AND (live=0 OR first_seen<?)""",
            (board, now - DAY),
        )
        db.execute("UPDATE priority_boards SET last_ok=? WHERE board=?", (now, board))
    lines = [
        f"{board} | {'baseline saved silently' if baseline else 'checked'} | {len(rows)} listings"
    ]
    candidates = db.execute(
        """SELECT * FROM priority_posts WHERE board=? AND live=1
             AND state IN ('ready','undated') ORDER BY first_seen DESC,ident""",
        (board,),
    ).fetchall()
    sent = 0
    for row in candidates:
        if not _target(row["title"]):
            # This can be a pending observation saved before a title correction.
            with db:
                db.execute("UPDATE priority_posts SET state='held' WHERE board=? AND ident=?",
                           (board, row["ident"]))
            continue
        labels = market.segment(
            {**dict(row), "source": board, "company": company}, evidence=evidence
        )
        date = (
            _stamp(row["published"])
            if row["published"] is not None
            else "unknown; first appearance only"
        )
        text = (
            f"{company} | {row['title']}\n{labels['market_label']} | "
            f"{', '.join(labels['company_tags'])}\n{row['location']}\n"
            f"First observed: {_stamp(row['first_seen'])}\nEmployer publication: "
            f"{date}\n{row['url']}\nCheck level and eligibility before applying."
        )
        lines.append(text)
        if not send or (row["state"] == "undated" and not undated) or sent >= MAX_SEND:
            continue
        with db:
            reserved = db.execute(
                """UPDATE priority_posts SET state='uncertain' WHERE
                   board=? AND ident=? AND state IN ('ready','undated') AND live=1""",
                (board, row["ident"]),
            ).rowcount
        if reserved:
            # A timeout can happen after acceptance. Don't duplicate a message
            # by automatically retrying an ambiguous send.
            if not deliver(text, config):
                raise WatchError(f"{board} delivery uncertain for {row['ident']}. Check Telegram.")
            with db:
                db.execute(
                    "UPDATE priority_posts SET state='sent' WHERE board=? AND ident=?",
                    (board, row["ident"]),
                )
            sent += 1
    if send:
        lines.append(f"Telegram accepted {sent} alerts")
    return lines


def _resolve(db, board, ident, accepted):
    """Only release an ambiguous receipt after the owner has checked Telegram."""
    with db:
        n = db.execute(
            """UPDATE priority_posts SET state=CASE
                       WHEN ? THEN 'sent' WHEN published IS NULL THEN 'undated'
                       ELSE 'ready' END WHERE board=? AND ident=? AND state='uncertain'""",
            (accepted, board, ident),
        ).rowcount
    if not n:
        raise WatchError("No uncertain delivery matches that board and posting.")
    return "Delivery state updated. No alert sent."


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--board", action="append", default=[], metavar="KIND:SLUG")
    p.add_argument("--list", action="store_true", help="show available registered boards")
    p.add_argument("--db", type=Path, default=STATE)
    p.add_argument("--interval-minutes", type=int, default=1440)
    p.add_argument("--send", action="store_true", help="send to the configured Telegram chat")
    p.add_argument(
        "--include-undated",
        action="store_true",
        help="also send new appearances with unknown publication",
    )
    p.add_argument(
        "--dry-run", action="store_true", help="preview alerts and maintain local state (default)"
    )
    resolution = p.add_mutually_exclusive_group()
    resolution.add_argument("--resolve-accepted", metavar="IDENT")
    resolution.add_argument("--resolve-unsent", metavar="IDENT")
    args = p.parse_args(argv)
    registry = boards()
    if args.list:
        print("\n".join(f"{k}  {v}" for k, v in sorted(registry.items())))
        return 0
    selected = list(dict.fromkeys(args.board))
    if not 1 <= len(selected) <= MAX_BOARDS or any(b not in registry for b in selected):
        p.error(f"choose 1 to {MAX_BOARDS} registered boards with --board; see --list")
    if args.interval_minutes * 60 < MIN_INTERVAL:
        p.error("minimum interval is 15 minutes (choose a cadence permitted by the source)")
    ident = args.resolve_accepted or args.resolve_unsent
    if ident and (len(selected) != 1 or args.send or args.dry_run):
        p.error("to resolve a receipt, select its one board and omit delivery options")
    if args.send and args.dry_run:
        p.error("--send and --dry-run cannot be combined")
    if args.send and not notify.configured(config):
        p.error("set the owner Telegram bot and chat in local .env before using --send")
    args.db.parent.mkdir(parents=True, exist_ok=True)
    rc = 0
    evidence = market.load_evidence()
    with closing(sqlite3.connect(args.db)) as db:
        db.row_factory = sqlite3.Row
        _init(db)
        if ident:
            try:
                print(_resolve(db, selected[0], ident, bool(args.resolve_accepted)))
                return 0
            except WatchError as exc:
                print(exc)
                return 1
        for i, board in enumerate(selected):
            if i:
                time.sleep(0.3)
            try:
                print(
                    "\n".join(
                        _scan(
                            db,
                            board,
                            registry[board],
                            int(time.time()),
                            args.interval_minutes * 60,
                            snapshot,
                            args.send,
                            args.include_undated,
                            notify.send,
                            evidence,
                        )
                    )
                )
            except WatchError as exc:
                rc = 1
                print(exc)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
