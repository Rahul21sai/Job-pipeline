"""Kill and restart the real worker process around one Telegram send."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from jobfinder import monitor_state, watch

WORKER = Path(__file__).parent / "fixtures" / "monitor_worker.py"
OK = (200, {"ok": True, "result": {}})


def listing(i):
    return dict(id=i, absolute_url=f"https://boards.greenhouse.io/hackerrank/jobs/{i}",
                title="Software Engineer I", location={"name": "Bengaluru, India"},
                content="Minimum 0 years of experience.", first_published=watch._stamp(time.time() - 5))


def until(check, message, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.05)
    pytest.fail(message)


class Bench:
    def __init__(self, work):
        self.work, self.received, self.replies = work, [], []
        self.hold, self.release = False, threading.Event()
        self.workers = []
        bench = self

        class Telegram(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                bench.received.append(body["text"])
                if bench.hold:  # Accepted by the provider. The reply never reaches the worker.
                    bench.release.wait(30)
                    return
                status, reply = bench.replies.pop(0) if bench.replies else OK
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Telegram)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def board(self, *jobs):
        partial = self.work / "board.tmp"
        partial.write_text(json.dumps(jobs), encoding="utf-8")

        def swap():
            try:
                partial.replace(self.work / "board.json")
                return True
            except PermissionError:  # Windows refuses while the worker reads the file.
                return False

        until(swap, "board file stayed locked")

    def start(self):
        worker = subprocess.Popen([sys.executable, str(WORKER), str(self.work),
                                   str(self.server.server_port)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.workers.append(worker)
        return worker

    def kill(self, worker):
        worker.kill()  # No cleanup handler can run.
        worker.wait(10)

    def query(self, sql):
        try:
            with closing(sqlite3.connect(self.work / "watch.db", timeout=10)) as db:
                return db.execute(sql).fetchall()
        except sqlite3.OperationalError:
            return []  # The worker has not created this table yet.

    def state(self, i=2):
        rows = self.query(f"SELECT state FROM priority_posts WHERE ident='id:{i}'")
        return rows[0][0] if rows else None

    def polls(self, count=2):
        """Wait for complete checks by the running worker."""
        for _ in range(count):
            last = self.query("SELECT last_ok FROM priority_boards")
            until(lambda: self.query("SELECT last_ok FROM priority_boards") != last, "no new check")

    def baseline(self):
        self.board(listing(1))
        worker = self.start()
        until(lambda: self.state(1) == "baseline", "no baseline")
        return worker

    def close(self):
        self.release.set()
        for worker in self.workers:
            if worker.poll() is None:
                self.kill(worker)
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def bench(tmp_path):
    item = Bench(tmp_path)
    yield item
    item.close()


def test_restart_after_delivery_never_repeats_the_alert(bench):
    worker = bench.baseline()
    bench.board(listing(1), listing(2))
    until(lambda: bench.state() == "sent", "alert not sent")
    bench.kill(worker)
    bench.start()
    bench.polls()
    assert len(bench.received) == 1 and "/jobs/2" in bench.received[0]


def test_kill_between_acceptance_and_receipt_holds_the_alert(bench, monkeypatch):
    bench.hold = True
    worker = bench.baseline()
    bench.board(listing(1), listing(2))
    until(lambda: bench.received, "no send attempt")
    bench.kill(worker)
    assert bench.state() == "uncertain"
    bench.hold = False
    bench.release.set()
    worker = bench.start()
    bench.polls()
    assert len(bench.received) == 1 and bench.state() == "uncertain"
    bench.kill(worker)
    # The owner checked the chat and found no message. Exactly one retry follows.
    monkeypatch.setattr(watch, "STATE", bench.work / "watch.db")
    monitor_state.resolve("greenhouse:hackerrank", "id:2", False)
    bench.start()
    until(lambda: bench.state() == "sent", "released alert not sent")
    assert len(bench.received) == 2


def test_lost_reply_is_held_while_the_worker_keeps_running(bench):
    bench.hold = True
    bench.release.set()  # Close the connection at once, without any reply.
    bench.baseline()
    bench.board(listing(1), listing(2))
    until(lambda: bench.received and bench.state() == "uncertain", "attempt not held")
    bench.polls(3)
    assert len(bench.received) == 1 and bench.state() == "uncertain"
    assert not bench.query("SELECT * FROM monitor_retries")


def test_telegram_429_waits_then_sends_once(bench):
    bench.replies = [(429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 3}})]
    bench.baseline()
    bench.board(listing(1), listing(2))
    until(lambda: len(bench.received) == 1, "no first attempt")
    refused = time.monotonic()
    # The message's own backoff is 30 seconds, longer than the provider asked for.
    until(lambda: bench.query("SELECT due FROM monitor_retries"), "refusal not recorded")
    assert bench.state() == "ready"
    with closing(sqlite3.connect(bench.work / "watch.db", timeout=10)) as db, db:
        db.execute("UPDATE monitor_retries SET due=0")
    until(lambda: bench.state() == "sent", "alert not retried")
    assert time.monotonic() - refused >= 2
    bench.polls()
    assert len(bench.received) == 2


def test_second_worker_exits_without_sending(bench):
    bench.baseline()
    second = bench.start()
    assert second.wait(15) != 0
    bench.board(listing(1), listing(2))
    until(lambda: bench.state() == "sent", "first worker stopped")
    assert len(bench.received) == 1
