"""Windows sign-in service for a local dashboard, public collector and preview monitor."""
from __future__ import annotations

import _thread
from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "private"
ADDRESS = PRIVATE / "dashboard-url.txt"
HALT = PRIVATE / "session.stop"
WORKERS = ("dashboard", "collector", "monitor")
LOCKS = {"supervisor": "session-lock.db", "dashboard": "desktop-lock.db",
         "collector": "collector-lock.db", "monitor": "monitor-lock.db"}


@contextmanager
def claim(name):
    """OS-released leases. Dashboard and monitor already hold their own in production."""
    path = ROOT / "data" / LOCKS[name]
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=0)) as db:
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", 0) & 255 not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            yield False
        else:
            yield True


def running(name):
    if not (ROOT / "data" / LOCKS[name]).is_file():
        return False
    with claim(name) as acquired:
        return not acquired


def worker_status():
    return {name: running(name) for name in LOCKS}


def address():
    try:
        value = ADDRESS.read_text(encoding="ascii").strip()
        port = urlsplit(value).port
        if port and value == f"http://127.0.0.1:{port}/":
            return value
    except (OSError, ValueError):
        pass
    return ""


def ready_address():
    """Only open a loopback dashboard after the local API confirms it is ready."""
    url = address()
    if not url:
        return ""
    try:
        with closing(HTTPConnection("127.0.0.1", urlsplit(url).port, timeout=2)) as connection:
            connection.request("GET", "/api/health")
            response = connection.getresponse()
            if response.status == 200 and json.loads(response.read(2048)).get("status") == "ready":
                return url
    except (OSError, HTTPException, AttributeError, ValueError):
        pass
    return ""


def _log(event):
    with (PRIVATE / "supervisor.log").open("a", encoding="utf8") as out:
        print(time.strftime("%Y-%m-%dT%H:%M:%S%z"), event, file=out)


def spawn(action):
    child = "supervisor" if action == "supervise" else action
    log = PRIVATE / f"{child}-session.log"
    if log.exists() and log.stat().st_size > 2_000_000:
        log.replace(log.with_suffix(".log.previous"))
    # Task Scheduler can start the supervisor below normal priority. Keep
    # interactive searches and time-sensitive polls at ordinary app priority.
    flags = subprocess.CREATE_NO_WINDOW
    if action in WORKERS:
        flags |= subprocess.NORMAL_PRIORITY_CLASS
    with log.open("ab") as output:
        return subprocess.Popen(
            [str(ROOT / ".venv/Scripts/python.exe"), "-I", "-X", "utf8", "-u", str(Path(__file__).resolve()), action],
            cwd=ROOT, creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
        )


def _watch(name, stopped):
    while not stopped.wait(0.5):
        if HALT.exists() or (PRIVATE / f"{name}.stop").exists():
            stopped.set()
            if name != "collector":
                _thread.interrupt_main()
            return


def _daily_alerts(stopped):
    """Keep opted-in daily summaries independent from board and page work."""
    from jobfinder import new_job_mail

    previous = None
    while not stopped.is_set():
        try:
            status = new_job_mail.tick()
        except Exception as exc:
            status = f"check failed {type(exc).__name__}"
        if status != previous and status != "disabled":
            _log("daily alerts " + status)
        previous = status
        stopped.wait(60)


def worker(name):
    sys.path.insert(0, str(ROOT))
    os.environ["JF_HOSTED"] = "0"
    stopped = threading.Event()
    threading.Thread(target=_watch, args=(name, stopped), daemon=True).start()
    if name == "monitor":
        from jobfinder import monitor
        return monitor.main(["run", "--preview"])
    if name == "collector":
        with claim("collector") as acquired:
            if acquired:
                from jobfinder import collection
                daily = threading.Thread(target=_daily_alerts, args=(stopped,),
                                         name="roletrail-daily-alerts", daemon=True)
                daily.start()
                try:
                    collection._loop(stopped)
                finally:
                    stopped.set()
                    daily.join(timeout=30)
        return 0
    from tools import launch_roletrail
    from jobfinder.web import app
    app.state.local_workers = worker_status
    launch_roletrail.open_window = lambda url: ADDRESS.write_text(url, encoding="ascii")
    return launch_roletrail.main([])


def reconcile(children, failures, retry_at, started, now):
    """Only restart a missing role. An adopted, already-running role keeps its own lease."""
    for name in WORKERS:
        if HALT.exists():
            return
        try:
            child = children.get(name)
            if child is not None:
                code = child.poll()
                if code is None:
                    continue
                del children[name]
                failures[name] = 1 if now - started[name] >= 300 else min(failures.get(name, 0) + 1, 7)
                retry_at[name] = now + min(120, 2 ** failures[name])
                _log(f"{name} exit={code} retry_in={int(retry_at[name]-now)}s")
            if now < retry_at.get(name, 0) or running(name):
                continue
            (PRIVATE / f"{name}.stop").unlink(missing_ok=True)
            if name == "dashboard":
                ADDRESS.unlink(missing_ok=True)
            children[name] = spawn(name)
            started[name] = now
            _log(f"{name} started pid={children[name].pid}")
        except (OSError, sqlite3.Error) as exc:
            retry_at[name] = now + 15
            _log(f"{name} start failed {type(exc).__name__} retry_in=15s")


def supervise():
    with claim("supervisor") as acquired:
        if not acquired:
            return 0
        HALT.unlink(missing_ok=True)
        _log(f"supervisor started pid={os.getpid()}")
        children, failures, retry_at, started = {}, {}, {}, {}
        while not HALT.exists():
            reconcile(children, failures, retry_at, started, time.monotonic())
            time.sleep(2)
        # Leave the stop signal set until every existing worker has noticed it.
        for child in children.values():
            child.wait()
        _log("supervisor stopped")
    return 0


def main(action):
    os.chdir(ROOT)
    PRIVATE.mkdir(exist_ok=True)
    if action in WORKERS:
        return worker(action)
    if action == "supervise":
        return supervise()
    if action == "status":
        print(json.dumps(worker_status()))
        return 0
    if action == "stop":
        HALT.touch()
        for name in WORKERS:
            (PRIVATE / f"{name}.stop").touch()
        for _ in range(120):
            if not any(running(n) for n in LOCKS):
                print("RoleTrail stopped.")
                return 0
            time.sleep(1)
        raise SystemExit("Waiting for an in-progress source check to close. Check private/supervisor.log.")
    if action not in ("start", "open"):
        raise SystemExit("Choose start, open, stop or status.")
    if not running("supervisor"):
        spawn("supervise")
    for _ in range(240):
        if running("dashboard") and (url := ready_address()):
            print(url)
            if action == "open":
                os.startfile(url)
            return 0
        time.sleep(0.5)
    raise SystemExit("Dashboard not ready. Check private/supervisor.log and private/dashboard-session.log.")


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print(f"Local session failed: {type(error).__name__}", file=sys.stderr)
        sys.exit(1)
