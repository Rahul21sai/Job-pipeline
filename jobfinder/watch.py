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
from functools import lru_cache
from pathlib import Path
from urllib.parse import urldefrag

from . import alert_policy, config, database, eligibility, market, notify
from .discover import ats_boards, board_registry
from .profile import load_profile, search_preferences_path, search_settings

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


def snapshot(board, get=_get, sleep=time.sleep, *, capture=None):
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
        if capture is not None and kind == "greenhouse":
            url += "?content=true"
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
        # Validate before handing the snapshot to SQLite. An unexpected nested
        # location or invalid Unicode must fail only this provider's check.
        loc = "" if loc is None else loc
        mode = row.get("workplaceType")
        posting_id = row.get("id")
        if (not isinstance(loc, str) or (mode is not None and not isinstance(mode, str))
                or (posting_id is not None and type(posting_id) not in (int, str))):
            raise WatchError("invalid listing location, workplace type or ID")
        if mode or row.get("isRemote") is True:
            loc = f"{loc} {mode or 'Remote'}".strip()
        ident = (
            "id:" + str(posting_id)
            if posting_id not in (None, "")
            else "url:" + urldefrag(url).url
        )
        try:
            if any(b"\0" in value.encode("utf-8") for value in (title, loc, url, ident)):
                raise WatchError("invalid listing text")
        except UnicodeEncodeError:
            raise WatchError("invalid listing text") from None
        if ident in out:
            raise WatchError("duplicate ID in board snapshot")
        if capture is not None:
            capture[ident] = row
        out[ident] = (title, loc, url, _time(pub), _time(deadline))
    return out


def _target(title, preferences=None):
    level = eligibility.title_level(title)
    if level is not None and level > 2:
        return False
    if re.search(r"\b(intern|support|manager|sales|contract|release engineer|"
                 r"automation engineer|automation platform)\b", eligibility._tokens(title)):
        return False
    if preferences is None:
        preferences, _ = search_settings(search_preferences_path())
    return eligibility.matches_target_title(title, preferences)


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


def priority_order(rows, prefer_india):
    if not prefer_india:
        return rows

    def rank(row):
        area = market.market_area(row["location"], distinguish_worldwide=True)
        tier = 0 if area in ("india", "remote_india") else 1 if area == "remote_worldwide" else 2
        return tier, row["first_seen"], row["ident"]

    return sorted(rows, key=rank)


def alert_text(row, board, company, evidence):
    labels = market.segment(
        {**dict(row), "source": board, "company": company}, evidence=evidence
    )
    date = (
        _stamp(row["published"])
        if row["published"] is not None
        else "unknown; first appearance only"
    )
    return (
        f"{company} | {row['title']}\n{labels['market_label']} | "
        f"{', '.join(labels['company_tags'])}\n{row['location']}\n"
        f"First observed: {_stamp(row['first_seen'])}\nEmployer publication: "
        f"{date}\n{row['url']}\nCheck level and eligibility before applying."
    )


def _scan(db, board, company, now, interval, fetch, send, undated, deliver, evidence,
          *, prefer_india=False, include_delayed=False, observe_only=False,
          cooldown_key=None, observation_clock=None, target=None, on_snapshot=None,
          screen=None, on_decisions=None):
    preferences, _ = search_settings(search_preferences_path())
    platform = cooldown_key or board.partition(":")[0]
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
                (platform, (int(observation_clock()) if observation_clock else now)
                 + max(interval, min(_pause(exc.retry_after, now), 2**34))),
            )
        raise WatchError(f"{board} rate limited. Cooldown saved.") from None
    except Exception as exc:
        raise WatchError(
            f"{board} check failed ({type(exc).__name__}). Prior snapshot kept."
        ) from None
    if observation_clock is not None:
        now = int(observation_clock())
    previous = prev["last_ok"] if prev else None
    gap_limit = max(DAY, 2 * interval)
    if (observe_only and interval < DAY and previous is not None
            and prev["next_poll"] == previous + DAY):
        # The first monitor check after a daily watch is already at least
        # one day later. Keep the previous cadence's gap tolerance for that
        # transition only. Never shorten a claim or relax posting freshness.
        gap_limit = 2 * DAY
    baseline = previous is None or now - previous > gap_limit

    def screened(ident, observation):
        try:
            return bool(screen) and not screen(ident, observation)
        except Exception as exc:
            # Roll back this board only. Never alert on an unfinished check.
            raise WatchError(
                f"{board} eligibility check failed ({type(exc).__name__}). Prior snapshot kept."
            ) from exc

    @lru_cache(maxsize=4096)
    def match(title, location):
        return target(title, location, preferences) if target else _target(title, preferences)

    with db:
        if on_snapshot:
            db.execute("BEGIN IMMEDIATE")
            on_snapshot(db, board, rows, now, baseline, match)
        db.execute("UPDATE priority_posts SET live=0 WHERE board=?", (board,))
        pending = {r["ident"]: r for r in db.execute("""
            SELECT ident,title,location,first_seen,published,state FROM priority_posts
            WHERE board=? AND state IN ('ready','undated','non_target','screened')""", (board,))}
        qualified = []
        for ident, (title, loc, url, pub, end) in rows.items():
            live = int(end is None or end > now)
            prior = pending.get(ident)
            # Already validated publication times survive later polls while the
            # item is queued. A corrected time must qualify on its own merits.
            floor = now - DAY
            if not include_delayed:
                if prior is None:
                    floor = max(floor, previous or 0)
                elif prior["published"] != pub or prior["state"] == "undated":
                    floor = max(floor, prior["first_seen"] - interval)
            if baseline:
                state = "baseline"
            elif not live:
                state = "held"
            elif pub is not None and not floor <= pub <= now:
                state = "backfill"
            elif not match(title, loc):
                state = "non_target"
            elif screened(ident, rows[ident]):
                # Saved for the catalog without an alert. Checked again on every
                # poll, so a corrected location can still qualify.
                state = "screened"
            else:
                state = "undated" if pub is None else "ready"
                qualified.append(ident)
            db.execute(
                """INSERT INTO priority_posts VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(board,ident) DO UPDATE SET title=excluded.title,
                location=excluded.location,url=excluded.url,deadline=excluded.deadline,
                published=excluded.published,live=excluded.live,
                state=CASE
                    WHEN priority_posts.state IN ('ready','undated','non_target','screened')
                    THEN excluded.state
                    ELSE priority_posts.state END""",
                (board, ident, title, loc, url, now, pub, end, live, state),
            )
        if on_decisions:
            on_decisions(db, board, qualified, now)
        # A disappeared or expired ID cannot return as a fresh alert later.
        db.execute(
            """UPDATE priority_posts SET state='held' WHERE board=? AND
            state IN ('ready','undated','non_target','screened') AND (live=0 OR first_seen<?)""",
            (board, now - DAY),
        )
        db.execute("UPDATE priority_boards SET last_ok=? WHERE board=?", (now, board))
    lines = [
        f"{board} | {'baseline saved silently' if baseline else 'checked'} | {len(rows)} listings"
    ]
    if observe_only:
        # The monitor drains the persisted ready/undated rows independently of
        # fetches. No delivery can precede the durable snapshot commit.
        return lines
    candidates = db.execute(
        """SELECT * FROM priority_posts WHERE board=? AND live=1
             AND state IN ('ready','undated') ORDER BY first_seen DESC,ident""",
        (board,),
    ).fetchall()
    sent = 0
    for row in priority_order(candidates, prefer_india):
        text = alert_text(row, board, company, evidence)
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
        # The local monitor and the standalone watcher share this queue. Resolve
        # both records together so a released job is eligible for a fresh claim.
        if not config.hosted() and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='monitor_receipts'"
        ).fetchone():
            if accepted:
                db.execute("""UPDATE monitor_receipts SET accepted_at=?
                    WHERE board=? AND ident=? AND accepted_at IS NULL""",
                           (int(time.time()), board, ident))
            else:
                db.execute("""DELETE FROM monitor_receipts
                    WHERE board=? AND ident=? AND accepted_at IS NULL""", (board, ident))
    return "Delivery state updated. No alert sent."


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--board", action="append", default=[], metavar="KIND:SLUG")
    p.add_argument("--list", action="store_true", help="show available registered boards")
    p.add_argument("--db", type=Path, default=STATE)
    p.add_argument("--interval-minutes", type=int, default=1440)
    p.add_argument("--prepare", action="store_true",
                   help="save priority jobs and make local drafts from private/priority-master.txt")
    p.add_argument("--prefer-india", action="store_true", help="serve India matches first")
    p.add_argument("--include-delayed", action="store_true",
                   help="include first appearances published in the last day before the prior poll")
    p.add_argument("--loop", action="store_true", help="stay running and check when due")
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
    if args.prepare and (args.dry_run or config.hosted()):
        p.error("--prepare requires local mode without --dry-run")
    if ident and (args.loop or args.prepare):
        p.error("resolve one delivery separately from watching or preparing jobs")
    if args.prepare:
        from . import priority_prepare
        if not priority_prepare.MASTER.is_file():
            print("No private/priority-master.txt. Matches will be saved without new drafts.")
    database.prepare_parent(args.db)
    evidence = market.load_evidence()
    with closing(database.connect(args.db, namespace="watch")) as db:
        db.row_factory = sqlite3.Row
        _init(db)
        if ident:
            try:
                print(_resolve(db, selected[0], ident, bool(args.resolve_accepted)))
                return 0
            except WatchError as exc:
                print(exc)
                return 1
        while True:
            rc = 0
            for i, board in enumerate(selected):
                if i:
                    time.sleep(0.3)
                now = int(time.time())
                raw = {}

                def fetch(key):
                    return snapshot(key, capture=raw)

                try:
                    lines = _scan(db, board, registry[board], now, args.interval_minutes * 60,
                                  fetch, args.send, args.include_undated, notify.send, evidence,
                                  prefer_india=args.prefer_india, include_delayed=args.include_delayed,
                                  screen=alert_policy.for_snapshot(
                                      board, registry[board], raw, load_profile()))
                    print("\n".join(lines), flush=True)
                except WatchError as exc:
                    rc = 1
                    print(exc, flush=True)
                # Only a validated snapshot updates last_ok. An uncertain Telegram
                # receipt must not suppress preparation, or cause an automatic resend.
                if args.prepare and raw and db.execute(
                        "SELECT 1 FROM priority_boards WHERE board=? AND last_ok=?",
                        (board, now)).fetchone():
                    try:
                        results = priority_prepare.capture(db, board, registry[board], raw, now,
                                                           args.include_undated, MAX_SEND,
                                                           args.prefer_india)
                        for message in results:
                            print(message, flush=True)
                    except Exception as exc:
                        rc = 1
                        print(f"{board} preparation failed ({type(exc).__name__}). "
                              "Check the private master and saved jobs. Live items retry on the next poll.",
                              flush=True)
            if not args.loop:
                break
            reservations = dict(db.execute("SELECT board,next_poll FROM priority_boards"))
            cooldowns = dict(db.execute("SELECT platform,until_at FROM priority_limits"))
            due = min(max(reservations.get(key, 0), cooldowns.get(key.partition(":")[0], 0))
                      for key in selected)
            try:
                time.sleep(max(1, due - time.time() + 1))
            except KeyboardInterrupt:
                break
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
