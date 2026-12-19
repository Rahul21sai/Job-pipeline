"""Persistent employer-board monitoring and personal alerts on one durable host."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, replace
import json
from pathlib import Path
import signal
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from . import (alert_policy, config, connector_vault, market, monitor_changes as changes, monitor_delivery, monitor_state as state,
               outage, priority_prepare, provider_setup_service, store, watch)
from .discover.base import employer_identity
from .monitor_state import status_report
from .profile import load_profile

DEFAULT_BOARDS = {"greenhouse:hackerrank": 1, "greenhouse:observeai": 1,
                  "greenhouse:groww": 3, "ashby:g2": 1, "lever:paytm": 3}


def _diagnostic(stage, error, board=""):
    """Log the failing operation without serializing paths, provider replies or credentials."""
    code = getattr(error, "sqlite_errorcode", None)
    detail = f" sqlite_code={code}" if isinstance(code, int) else ""
    label = f" board={board}" if board else ""
    print(f"{watch._stamp(time.time())} monitor stage={stage}{label} "
          f"error={type(error).__name__}{detail}", flush=True)


@dataclass(frozen=True)
class Source:
    board: str
    company: str
    seconds: int
    page: object | None = None

    @property
    def platform(self):
        return ("page:" + urlsplit(self.page.url).hostname if self.page
                else self.board.partition(":")[0])


@dataclass(frozen=True)
class Settings:
    sources: tuple[Source, ...]
    delivery: str
    prepare: bool
    scope: str = "profile"
    change_alerts: bool = False
    collection: bool = False
    applications: bool = False
    outage: bool = False


def telegram_ready():
    with connector_vault.snapshot("telegram_alerts"):
        token = config.env("TELEGRAM_BOT_TOKEN").strip()
        chat = config.env("TELEGRAM_CHAT_ID").strip()
    if not (token or chat):
        return False
    try:
        provider_setup_service.validate("telegram_alerts", {"token": token, "chat_id": chat})
    except provider_setup_service.Invalid:
        raise ValueError("Check TELEGRAM_BOT_TOKEN and the private TELEGRAM_CHAT_ID.") from None
    return True


def load_settings(directory: Path | None = None, *, preview=False):
    if config.hosted():
        raise ValueError("The monitor needs persistent storage outside the Vercel request process.")
    directory = directory or config.ROOT / "private"
    path = directory / "monitor.json"
    try:
        options = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    except (OSError, ValueError):
        raise ValueError("Check the JSON in private/monitor.json.") from None
    settings = settings_from_options(directory, options, preview=preview)
    return replace(settings, outage=bool(outage.address()))


def settings_from_options(directory, options, *, preview=False):
    if not isinstance(options, dict) or set(options) - {"boards","delivery","prepare","scope","change_alerts"}:
        raise ValueError("Use only boards, delivery, prepare, scope and change_alerts in private/monitor.json.")
    scope = options.get("scope", "profile")
    alerts = options.get("change_alerts", False)
    if scope not in ("profile", "bengaluru_tech") or type(alerts) is not bool:
        raise ValueError("Check scope and change_alerts in private/monitor.json.")
    boards = options.get("boards", DEFAULT_BOARDS)
    delivery = options.get("delivery", "auto")
    prepare = options.get("prepare", True)
    if not isinstance(boards, dict) or type(prepare) is not bool or delivery not in ("auto","preview","telegram"):
        raise ValueError("Check boards, delivery and prepare in private/monitor.json.")
    sources = []
    known = watch.boards()
    for key, minutes in boards.items():
        if key not in known or type(minutes) is not int or not 1 <= minutes <= 1440:
            raise ValueError("Use registered board keys and integer intervals from 1 to 1440 minutes.")
        sources.append(Source(key, known[key], minutes * 60))
    pages = directory / "crawl-pages.json"
    if pages.exists():
        from .discover import crawl_pages
        for key, page in crawl_pages.load_pages(pages).items():
            sources.append(Source(key, page.company, page.interval_minutes * 60, page))
    if not 1 <= len(sources) <= 120:
        raise ValueError("Choose 1 to 120 boards and career pages in total.")
    if preview or delivery == "preview":
        delivery = "preview"
    elif telegram_ready():
        delivery = "telegram"
    elif delivery == "telegram":
        raise ValueError("Telegram is required. Set the personal bot and chat ID in .env.")
    else:
        delivery = "preview"
    return Settings(tuple(sources), delivery, prepare, scope, alerts)


def _fetch(source, raw):
    if source.page:
        from .discover import crawl_pages
        return crawl_pages.snapshot(source.page, capture=raw)

    # Requests have both a byte budget and an elapsed-time budget. An incomplete
    # board must never be interpreted as a disappearance of every other job.
    import requests
    started = time.monotonic()
    remaining = 24 * 1024 * 1024

    def get(url):
        nonlocal remaining
        if time.monotonic() - started > 60:
            raise watch.WatchError("Board time limit exceeded.")
        with requests.get(url, headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
                          timeout=(15, 20), allow_redirects=False, stream=True) as response:
            if response.status_code == 429:
                raise watch.Limited(response.headers.get("Retry-After"))
            if response.status_code != 200:
                raise watch.WatchError("Board unavailable.")
            data = bytearray()
            for chunk in response.iter_content(65536):
                remaining -= len(chunk)
                if remaining < 0 or time.monotonic() - started > 60:
                    raise watch.WatchError("Board exceeds the polling budget.")
                data.extend(chunk)
            return json.loads(data)

    return watch.snapshot(source.board, get=get, capture=raw)


@dataclass(frozen=True)
class Observation:
    raw: dict | None
    at: int
    failed: bool = False


def poll(source, prepare, *, fetch=None, clock=time.time, scope="profile", notify=False):
    """One claimed request per board. Keep slow and failing feeds independent."""
    # The snapshot needs description text to compare edits, even when no
    # catalog or Studio work is requested. Only pass it on if opted in.
    raw = {}
    attempted = False
    limited = False
    rows = {}

    def read(_):
        nonlocal attempted, limited, rows
        attempted = True
        try:
            rows = (fetch or _fetch)(source, raw)
            return rows
        except watch.Limited:
            limited = True
            raise

    def snapshot(db, board, rows, now, baseline, match):
        changes.observe(db, board, rows, now, baseline, match, raw, notify)

    # The city-wide scope is a labelled title filter with no eligibility claim.
    profile = None if scope == "bengaluru_tech" else load_profile()
    screen = alert_policy.for_snapshot(source.board, source.company, raw, profile) if profile else None

    def decided(db, board, qualified, now):
        state.record_decisions(db, board, qualified, now, state.basis(profile))

    with closing(state.connect()) as db:
        try:
            watch._scan(db, source.board, source.company, int(clock()), source.seconds,
                        read, False, True, None, {}, include_delayed=True,
                        observe_only=True, cooldown_key=source.platform, observation_clock=clock,
                        target=changes.bengaluru_tech if scope == "bengaluru_tech" else None,
                        on_snapshot=snapshot, screen=screen, on_decisions=decided)
        except watch.WatchError:
            now = int(clock())
            state.record_failure(db, source, now, limited)
            return Observation(None, now, True)
        if not attempted:
            return Observation(None, int(clock()))
        with db:
            db.execute("""UPDATE monitor_sources SET failures=0,last_error=''
                          WHERE board=?""", (source.board,))
            checked = db.execute("SELECT last_ok FROM priority_boards WHERE board=?",
                                 (source.board,)).fetchone()[0]
        _sync_saved_jobs(source, rows, raw, checked, profile)
        return Observation(raw if prepare else None, int(clock()))


def _sync_saved_jobs(source, rows, raw, checked, profile):
    """Refresh known jobs even when no new alert or draft is due."""
    if not config.DB_PATH.is_file():
        return
    board = source.board
    live = {employer_identity(board, row[2], ident[3:] if ident.startswith("id:") else ""): ident
            for ident, row in rows.items()}

    def read(key):
        ident = live[key]
        title, _, url, _, deadline = rows[ident]
        return priority_prepare._posting(board, source.company, raw[ident],
                                         {"title": title, "url": url, "deadline": deadline})

    def sync():
        with store.session() as jobs:
            # Bound time spent on a competing broad import. Retry this local
            # transaction only, never the employer request or alert reservation.
            jobs.execute("PRAGMA busy_timeout=1200")
            # Read a consistent snapshot without monopolizing SQLite's writer
            # while decoding descriptions and assessing a full priority board.
            # A concurrent catalog commit makes the upgrade fail with BUSY_SNAPSHOT,
            # which retry_busy replays against fresh rows on a new connection.
            jobs.execute("BEGIN")
            store.sync_listings(jobs, board, live, checked, read, profile or load_profile())

    try:
        store.retry_busy(sync)
    except sqlite3.Error as exc:
        # The next complete check repeats the comparison. Alerts must not wait.
        _diagnostic("catalog-sync", exc, board)


def prepare_observation(source, observation):
    """Run on a separate connection after the alert becomes deliverable."""
    with closing(state.connect()) as db:
        error = ""
        try:
            messages = priority_prepare.capture(
                db, source.board, source.company, observation.raw, observation.at,
                include_undated=True, limit=15, prefer_india=True)
            if any("will retry" in s or "Skipped an unreadable" in s for s in messages):
                error = "Check the job description or master in Studio."
        except Exception as exc:
            db.rollback()
            _diagnostic("studio-capture", exc, source.board)
            error = "Draft preparation failed. Retrying live items on the next poll."
        with db:
            db.execute("UPDATE monitor_sources SET draft_error=? WHERE board=?", (error, source.board))
        return not error


def deliver_one(evidence):
    # Each worker thread owns its connection. Network waits never stall the heartbeat.
    try:
        with closing(state.connect()) as db:
            return state.dispatch(db, int(time.time()), evidence)
    except Exception as exc:
        # The provider might already have accepted the message. Leave any
        # committed reservation uncertain for owner review, never replay it.
        _diagnostic("dispatch", exc)
        return "failed"


def service_tick(name, stop):
    """One opt-in task per tick. Never log external payloads or contact details."""
    if stop.is_set():
        return
    try:
        if name == "collection":
            from . import collection

            collection.run_due(stop=stop, sources=collection.available_sources(collection.PROVENANCE))
        elif name == "applications":
            from .approvals import worker_tick

            worker_tick()
        elif name == "outage":
            result = outage.tick()
            if result in ("withheld", "failed"):
                print(f"Outage signal {result}. Check the job boards and this computer's network.", flush=True)
    except Exception as exc:
        _diagnostic(name, exc)


def _poll_task(source, settings):
    try:
        return poll(source, settings.prepare, scope=settings.scope,
                    notify=settings.change_alerts and settings.delivery == "telegram")
    except Exception as exc:
        # A snapshot claim may already have committed. A subsequent ordinary
        # poll will respect that claim and the provider's cooldown.
        _diagnostic("poll", exc, source.board)
        now = int(time.time())
        try:
            with closing(state.connect()) as db:
                state.record_failure(db, source, now, False)
        except sqlite3.Error as failure:
            _diagnostic("record-failure", failure, source.board)
        return Observation(None, now, True)


def run(settings, *, once=False, stop=None):
    """Poll different hosts concurrently. Serialize same-host traffic and delivery."""
    stop = stop or threading.Event()
    if once:
        settings = replace(settings, collection=False, applications=False, outage=False)
    services = {name: 0 for name in ("collection", "applications", "outage") if getattr(settings, name)}
    running = {}
    with state.singleton(), closing(state.connect()) as db:
        store.retry_busy(lambda: state.start(db, settings, int(time.time())))
        evidence = market.load_evidence()
        failed = False
        checked = set()
        fetching, preparing, latest, available = {}, {}, {}, {}
        retry_at = {}
        try:
            with (ThreadPoolExecutor(max_workers=4, thread_name_prefix="source") as pool,
                  ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio") as studio,
                  ThreadPoolExecutor(max_workers=1, thread_name_prefix="alerts") as alerts,
                  ThreadPoolExecutor(max_workers=3, thread_name_prefix="services") as jobs):
                sending = None
                next_delivery = 0
                last_beat = 0
                while not stop.is_set():
                    now = int(time.time())
                    try:
                        if now - last_beat >= 10 or last_beat > now:
                            state.repair_clock(db, now)
                            state.beat(db, now)
                            last_beat = now
                        due = state.due_times(db)
                    except sqlite3.OperationalError as exc:
                        _diagnostic("scheduler", exc)
                        # SQLite already waited up to ten seconds. Yield on a
                        # busy writer without tearing down in-flight workers.
                        if (getattr(exc, "sqlite_errorcode", 0) & 0xff) not in (
                                sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                            raise
                        if once:
                            return 1
                        stop.wait(5)
                        continue
                    for name, next_tick in services.items():
                        if time.monotonic() >= next_tick and (name not in running or running[name].done()):
                            running[name] = jobs.submit(service_tick, name, stop)
                            services[name] = time.monotonic() + (outage.EVERY if name == "outage" else 60)
                    for source, future in list(fetching.items()):
                        if not future.done():
                            continue
                        del fetching[source]
                        available[source.platform] = now + 1
                        observation = future.result()
                        if observation.failed:
                            failed = True
                            # The failure ledger may itself have been locked.
                            retry_at[source] = time.monotonic() + min(60, source.seconds)
                            print(f"{source.board} check failed. See /monitor.", flush=True)
                        elif observation.raw:
                            # Keep one complete snapshot per board while Studio is busy.
                            # A lengthy draft must not postpone another poll or alert.
                            latest[source] = observation
                    for source, future in list(preparing.items()):
                        if future.done():
                            del preparing[source]
                            try:
                                prepared = future.result()
                            except Exception as exc:
                                _diagnostic("studio", exc, source.board)
                                prepared = False
                            if not prepared:
                                failed = True
                                print(f"{source.board} needs a Studio review.", flush=True)
                    for source in list(latest):
                        if source not in preparing and not stop.is_set():
                            preparing[source] = studio.submit(prepare_observation, source, latest.pop(source))
                    pending = [s for s in settings.sources if s not in fetching
                               and time.monotonic() >= retry_at.get(s, 0)
                               and (not once or s not in checked) and due[s.board] <= now]
                    busy = {s.platform for s in fetching}
                    for source in sorted(pending, key=lambda s: due[s.board]):
                        if len(fetching) >= 4 or stop.is_set():
                            break
                        if source.platform in busy or available.get(source.platform,0) > now:
                            continue
                        checked.add(source)
                        busy.add(source.platform)
                        fetching[source] = pool.submit(_poll_task, source, settings)
                    done = once and not pending and not fetching and not preparing
                    if settings.delivery == "telegram" and not stop.is_set():
                        if sending is not None and sending.done():
                            status = sending.result()
                            sending = None
                            if status == "failed":
                                next_delivery = time.monotonic() + 30
                            if status:
                                print(f"Telegram delivery {status}.", flush=True)
                        if done:
                            status = deliver_one(evidence)
                            if status:
                                print(f"Telegram delivery {status}.", flush=True)
                                failed |= status != "accepted"
                        elif sending is None and not once and time.monotonic() >= next_delivery:
                            sending = alerts.submit(deliver_one, evidence)
                    if done:
                        break
                    stop.wait(1 if fetching or preparing or pending or settings.delivery == "telegram"
                              else min(10, max(1, min(due.values()) - now)))
        finally:
            store.retry_busy(lambda: state.beat(db, int(time.time()), False))
    return int(failed and once)


def describe(settings):
    print(f"{len(settings.sources)} sources · {settings.delivery} · "
          f"local capture {'on' if settings.prepare else 'off'}")
    print(f"Scope: {settings.scope} · Telegram changes: "
          f"{'on' if settings.change_alerts and settings.delivery == 'telegram' else 'off'}")
    if settings.delivery == "preview":
        print("Telegram preview only. No phone alerts. Configure your private Telegram bot and chat.")
    if settings.collection:
        print("Mail and social collection enabled for previously opted-in schedules.")
    if settings.applications:
        print("Authorized application worker enabled. Approved email can be sent independently of Telegram.")
    print(f"Outside outage warning: {'on' if settings.outage else 'off. Set JF_OUTAGE_URL to enable it'}")
    if settings.prepare and not priority_prepare.MASTER.is_file():
        print("Jobs will be saved without drafts. Add private/priority-master.txt for Studio.")
    for source in settings.sources:
        print(f"  {source.board}  {source.seconds // 60} min", flush=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    for name in ("run", "check"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--preview", action="store_true", help="disable sending while recording matches")
        if name == "run":
            cmd.add_argument("--with-collection", action="store_true",
                             help="process enabled mail and social schedules")
            cmd.add_argument("--with-applications", action="store_true",
                             help="process explicitly authorized application jobs")
            cmd.add_argument("--once", action="store_true", help="check currently due sources once")
    for name in ("boards", "chat-id", "health", "status", "test-alert", "test-outage", "uncertain"):
        commands.add_parser(name)
    updates = commands.add_parser("resolve-change")
    updates.add_argument("id", type=int)
    updates.add_argument("verdict", choices=["accepted", "dismiss"])
    resolution = commands.add_parser("resolve")
    resolution.add_argument("board")
    resolution.add_argument("ident")
    resolution.add_argument("verdict", choices=["accepted", "unsent"])
    args = p.parse_args(argv)
    try:
        if config.hosted():
            raise ValueError("Run the monitor on a persistent host outside Vercel.")
        if args.command == "boards":
            for key, company in sorted(watch.boards().items(), key=lambda item: item[1].casefold()):
                print(f"{key:36} {company}")
            return 0
        if args.command in ("status", "health"):
            report = status_report()
            if args.command == "status":
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0
            return 0 if report["state"] == "running" else 1
        if args.command == "uncertain":
            if watch.STATE.exists():
                with closing(state.connect()) as db:
                    for row in db.execute("""SELECT board,ident,url FROM priority_posts
                                             WHERE state='uncertain' ORDER BY first_seen"""):
                        print(json.dumps(list(row)))
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='monitor_events'").fetchone():
                        for row in db.execute("SELECT id,board,ident FROM monitor_events WHERE status='uncertain'"):
                            print(json.dumps(["change", *row]))
            return 0
        if args.command == "resolve-change":
            if not watch.STATE.exists():
                raise ValueError("No monitor database found.")
            with state.singleton(), closing(state.connect()) as db:
                changes.resolve(db, args.id, args.verdict == "accepted", int(time.time()))
            print("Change delivery state updated. No alert sent.")
            return 0
        if args.command == "resolve":
            print(state.resolve(args.board, args.ident, args.verdict == "accepted"))
            return 0
        if args.command == "chat-id":
            print(f"Save TELEGRAM_CHAT_ID={monitor_delivery.chat_id()} in your private .env.")
            return 0
        if args.command == "test-alert":
            if not telegram_ready():
                raise ValueError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in your private .env first.")
            result = monitor_delivery.deliver("RoleTrail test alert. Your personal notification channel is connected.")
            print(f"Telegram test {result.status}.")
            return int(result.status != "accepted")
        if args.command == "test-outage":
            url = outage.address()
            if not url:
                raise ValueError(f"Set {outage.KEY} in your private .env first.")
            sent = outage.signal(url)
            print("Outage signal accepted." if sent else "Outage signal failed. Check the address and network.")
            return int(not sent)
        settings = load_settings(preview=args.preview)
        if args.command == "run" and (args.with_collection or args.with_applications):
            if args.once or args.preview:
                raise ValueError("Optional workers require a continuous run without --preview.")
            settings = replace(settings, collection=args.with_collection, applications=args.with_applications)
        describe(settings)
        if any(s.page for s in settings.sources):
            from .discover import crawl_pages
            try:
                crawl_pages.check_dependencies()
            except watch.WatchError:
                print("Custom career pages need requirements-crawler.txt. Direct boards remain independent.")
                if args.command == "check" or all(s.page for s in settings.sources):
                    return 1
        if args.command == "check":
            return 0
        stop = threading.Event()
        prior = {}
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                prior[sig] = signal.signal(sig, lambda *_: stop.set())
        try:
            return run(settings, once=args.once, stop=stop)
        finally:
            for sig, handler in prior.items():
                signal.signal(sig, handler)
    except (OSError, sqlite3.Error, ImportError) as exc:
        _diagnostic("worker", exc)
        print(f"Monitor unavailable ({type(exc).__name__}). Check storage and installed requirements.")
        return 1
    except (ValueError, watch.WatchError) as exc:
        print(str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
