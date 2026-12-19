"""Exercise the continuous scheduler, shared watch state and delivery queue offline."""
from contextlib import closing
from importlib.util import find_spec
import json
from pathlib import Path
import sqlite3
import threading
import time

import pytest

from jobfinder import (config, market, monitor, monitor_delivery, monitor_state as state,
                       priority_prepare, store, watch)
from jobfinder.discover import crawl_pages

ROOT = Path(__file__).resolve().parents[1]
KEY = "greenhouse:hackerrank"
SRC = monitor.Source(KEY, "HackerRank", 60)
OTHER = monitor.Source("greenhouse:groww", "Groww", 300)
CFG = monitor.Settings((SRC,), "telegram", True)


def posting(i, now, title="Software Engineer I", location="Bengaluru, India"):
    return dict(id=i, absolute_url=f"https://boards.greenhouse.io/hackerrank/jobs/{i}",
                title=title, location={"name": location},
                content="Develop Python services. Minimum 0 years of experience.",
                first_published=watch._stamp(now - 10) if now else None)


def sample(*jobs):
    def fetch(source, raw):
        return watch.snapshot(source.board, get=lambda _: {"jobs": list(jobs)}, capture=raw)
    return fetch


def observe(now, *jobs):
    return monitor.poll(SRC, True, fetch=sample(*jobs), clock=lambda: now)


def deliver(db, now):
    return state.dispatch(db, now, market.load_evidence(), clock=lambda: now)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.db")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(priority_prepare, "MASTER", tmp_path / "master.txt")
    monkeypatch.setattr(monitor, "telegram_ready", lambda: False)
    monkeypatch.setattr(monitor_delivery, "deliver", lambda _: pytest.fail("unexpected Telegram"))
    return int(time.time()) - 100


@pytest.fixture
def queue(isolated):
    with closing(state.connect()) as db:
        state.start(db, CFG, isolated)
        yield db


def test_auto_preview_and_explicit_opt_in(tmp_path, monkeypatch, capsys):
    cfg = monitor.load_settings(tmp_path)
    expected = json.loads((ROOT / "examples/monitor.example.json").read_text())
    assert {s.board: s.seconds // 60 for s in cfg.sources} == expected["boards"]
    assert cfg.delivery == "preview" and cfg.prepare
    assert monitor.main(["boards"]) == 0
    assert KEY in capsys.readouterr().out
    assert monitor.main(["test-alert"]) == 1
    (tmp_path / "monitor.json").write_text('{"delivery":"telegram"}')
    with pytest.raises(ValueError, match="required"):
        monitor.load_settings(tmp_path)
    monkeypatch.setattr(monitor, "telegram_ready", lambda: True)
    assert monitor.load_settings(tmp_path).delivery == "telegram"
    assert monitor.load_settings(tmp_path, preview=True).delivery == "preview"
    monkeypatch.setattr(config, "hosted", lambda: True)
    assert monitor.main(["run", "--once"]) == 1
    assert not watch.STATE.exists()


@pytest.mark.parametrize("raw", ["?", "[]", '{"boards":{}}', '{"boards":{"greenhouse:hackerrank":true}}',
                                 '{"boards":{"greenhouse:groww":0}}', '{"boards":{"fake":2}}',
                                 '{"delivery":"everyone"}', '{"bot_token":"no"}', '{"prepare":1}'])
def test_bad_config_fails_before_activity(raw, tmp_path):
    (tmp_path / "monitor.json").write_text(raw)
    with pytest.raises(ValueError):
        monitor.load_settings(tmp_path)
    assert not watch.STATE.exists()


def test_lock_heartbeat_and_stop(isolated):
    assert monitor.status_report()["state"] == "not_started"
    with state.singleton(), closing(state.connect()) as db:
        with pytest.raises(ValueError, match="already running"), state.singleton():
            pytest.fail("second worker")
        state.start(db, CFG, isolated)
        assert monitor.status_report()["state"] == "stale"
        state.beat(db, int(time.time()))
        assert monitor.main(["health"]) == 0
        assert monitor.status_report()["master_available"] is False
        state.beat(db, int(time.time()), False)
        assert monitor.main(["health"]) == 1
    with state.singleton():
        assert monitor.status_report()["state"] == "stopped"


def test_persistent_queue_alert_and_evidence_only_draft(queue, isolated, monkeypatch):
    t = isolated
    priority_prepare.MASTER.write_text("Example Engineer\nExperience\n- Built Python services.\n"
                                       "- Maintained Redis clusters.")
    messages = []
    monkeypatch.setattr(monitor_delivery, "deliver",
                        lambda text: messages.append(text) or monitor_delivery.Delivery("accepted"))
    first = posting(1, t)
    observe(t, first)
    assert deliver(queue, t) is None
    assert observe(t+59, first).raw is None
    observed = observe(t+60, first, posting(2, t+60), posting(3, t+60, "QA Engineer"),
                       posting(4, t-90000))
    assert monitor.status_report()["sources"][0]["pending"] == 1
    state.start(queue, CFG, t+61)
    assert deliver(queue, t+62) == "accepted"
    assert len(messages) == 1 and "/jobs/2" in messages[0] and "First observed" in messages[0]
    assert not config.DB_PATH.exists()
    assert monitor.prepare_observation(SRC, observed)
    assert monitor.prepare_observation(SRC, observed)
    with store.session() as db:
        [v] = db.execute("SELECT * FROM resume_versions").fetchall()
        assert "Built Python services" in v["draft"] and "Redis" not in v["draft"]
        assert not v["approved_at"]
        assert not db.execute("SELECT * FROM applications").fetchall()
    observe(t+120, first, posting(2, t+60))
    assert deliver(queue, t+120) is None
    match = monitor.status_report()["recent"][0]
    assert match["accepted_at"] == t+62 and match["live"] == 1
    assert match["draft_ready"] is True and match["catalog_id"] == v["job_key"]
    with store.session() as db:
        db.execute("UPDATE jobs SET url='https://example.org/different'")
    assert "catalog_id" not in monitor.status_report()["recent"][0]


def test_declined_message_does_not_starve_others(queue, isolated, monkeypatch):
    t = isolated
    observe(t)
    observe(t+60, posting(2, None), posting(3, None))
    responses = iter(["deferred", "accepted", "accepted"])
    monkeypatch.setattr(monitor_delivery, "deliver", lambda _: monitor_delivery.Delivery(next(responses)))
    assert deliver(queue, t+60) == "deferred"
    assert deliver(queue, t+61) is None
    assert deliver(queue, t+62) == "accepted"
    assert deliver(queue, t+89) is None
    state.start(queue, CFG, t+90)
    assert deliver(queue, t+90) == "accepted"
    assert monitor.status_report()["sources"][0]["sent"] == 2


def test_shared_chat_cooldown_and_expired_queue(queue, isolated, monkeypatch):
    t = isolated
    observe(t)
    observe(t+60, posting(2, t+60), posting(3, None))
    monkeypatch.setattr(monitor_delivery, "deliver", lambda _: monitor_delivery.Delivery("deferred", 120))
    assert deliver(queue, t+60) == "deferred"
    assert deliver(queue, t+179) is None
    assert state.reserve(queue, t+60+watch.DAY+1) is None
    assert state.reserve(queue, t+60+601) is None
    assert state.reserve(queue, t+180)


@pytest.mark.parametrize("accepted", [True, False])
def test_recovery_after_loss_of_ack(queue, isolated, accepted):
    t = isolated
    observe(t)
    observe(t+60, posting(7, None))
    reserved = state.reserve(queue, t+60)
    state.start(queue, CFG, t+65)
    assert reserved["ident"] == "id:7" and state.reserve(queue, t+65) is None
    assert monitor.status_report()["sources"][0]["uncertain"] == 1
    state.resolve(KEY, reserved["ident"], accepted)
    assert (state.reserve(queue, t+70) is None) == accepted


def test_failure_and_rate_limit_isolate_provider(queue, isolated):
    t = isolated
    state.start(queue, monitor.Settings((SRC, OTHER), "preview", False), t)
    observe(t, posting(1, t))

    def limited(*_):
        raise watch.Limited("600")

    assert monitor.poll(SRC, False, fetch=limited, clock=lambda: t+60).failed
    assert state.due_times(queue) == {KEY: t+660, OTHER.board: t+660}
    assert observe(t+120).raw is None
    assert queue.execute("SELECT live FROM priority_posts").fetchone()[0] == 1
    assert observe(t+660, posting(1, t), posting(1, t)).failed
    assert state.due_times(queue)[KEY] == t+780
    assert not observe(t+780, posting(2, t+780)).failed
    rows = monitor.status_report()["sources"]
    assert next(s for s in rows if s["board"] == KEY)["failures"] == 0
    assert state.reserve(queue, t+780) is None  # Preview persists without sending.


def test_scheduler_success_and_failure_in_one_pass(isolated, monkeypatch):
    second = monitor.Source("ashby:g2", "G2", 120)
    cfg = monitor.Settings((SRC, second), "preview", False)
    both = threading.Barrier(2, timeout=5)

    def fetch(source, raw):
        both.wait()
        if source == SRC:
            raise watch.WatchError("Unavailable")
        return {}

    monkeypatch.setattr(monitor, "_fetch", fetch)
    assert monitor.run(cfg, once=True) == 1
    report = monitor.status_report()
    assert report["state"] == "stopped"
    assert {s["board"]: s["failures"] for s in report["sources"]} == {KEY: 1, second.board: 0}


def busy_error():
    error = sqlite3.OperationalError("private diagnostic")
    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
    return error


def test_unexpected_poll_failure_does_not_abort_healthy_boards(monkeypatch, capsys):
    second = monitor.Source("ashby:g2", "G2", 120)
    cfg = monitor.Settings((SRC, second), "preview", False)
    real_poll = monitor.poll

    def poll(source, *args, **kwargs):
        if source == SRC:
            raise busy_error()
        return real_poll(source, *args, fetch=lambda *_: {}, **kwargs)

    monkeypatch.setattr(monitor, "poll", poll)
    assert monitor.run(cfg, once=True) == 1
    sources = {s["board"]: s for s in monitor.status_report()["sources"]}
    assert sources[KEY]["failures"] == 1
    assert sources[second.board]["last_ok"]
    log = capsys.readouterr().out
    assert f"stage=poll board={KEY} error=OperationalError sqlite_code=5" in log
    assert "private diagnostic" not in log


def test_continuous_scheduler_recovers_from_locked_heartbeat(queue, monkeypatch, capsys):
    stop, waits = threading.Event(), []
    beat = state.beat

    def flaky(db, now, running=True):
        if not waits:
            # Force a genuine SQLite writer conflict without waiting ten seconds.
            db.execute("PRAGMA busy_timeout=0")
            queue.execute("BEGIN IMMEDIATE")
        else:
            db.execute("PRAGMA busy_timeout=10000")
        beat(db, now, running)

    def wait(delay):
        waits.append(delay)
        queue.rollback()
        if len(waits) > 1:
            stop.set()

    monkeypatch.setattr(state, "beat", flaky)
    monkeypatch.setattr(stop, "wait", wait)
    monkeypatch.setattr(monitor, "_fetch", sample())
    assert monitor.run(monitor.Settings((SRC,), "preview", False), stop=stop) == 0
    assert waits == [5, 1]
    assert monitor.status_report()["sources"][0]["last_ok"]
    assert "stage=scheduler error=OperationalError sqlite_code=5" in capsys.readouterr().out


def test_catalog_retry_rolls_back_and_does_not_repeat_fetch(queue, isolated, monkeypatch):
    with store.session() as db:
        db.execute("CREATE TABLE attempts(value INTEGER)")
    requested, attempts = [], []

    def sync(db, *_):
        attempts.append(1)
        db.execute("INSERT INTO attempts VALUES(?)", (len(attempts),))
        if len(attempts) == 1:
            raise busy_error()

    monkeypatch.setattr(store, "sync_listings", sync)
    result = monitor.poll(SRC, False, fetch=lambda *_: requested.append(1) or {},
                          clock=lambda: isolated)
    assert not result.failed and len(requested) == 1
    with store.session() as db:
        assert [r[0] for r in db.execute("SELECT * FROM attempts")] == [2]


def test_board_parse_leaves_collector_write_slot_free(isolated, monkeypatch):
    raw = {}
    rows = sample(posting(2, isolated), posting(3, isolated))(SRC, raw)
    original = priority_prepare._posting
    with store.session() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE scheduler_tick(value INTEGER)")
        for key, (title, _, url, _, deadline) in rows.items():
            item = original(KEY, SRC.company, raw[key], {"title": title, "url": url, "deadline": deadline})
            store.save_discovered_job(db, item)

    attempts = []

    def parse(*args):
        attempts.append(1)
        if len(attempts) == 1:
            with closing(sqlite3.connect(config.DB_PATH, timeout=0)) as other, other:
                other.execute("INSERT INTO scheduler_tick VALUES (1)")
        return original(*args)

    monkeypatch.setattr(priority_prepare, "_posting", parse)
    raw = {}
    rows = sample(posting(3, isolated, title="Python Engineer"))(SRC, raw)
    monitor._sync_saved_jobs(SRC, rows, raw, isolated, None)
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM scheduler_tick").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM jobs WHERE missing_since IS NOT NULL").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM jobs WHERE title='Python Engineer'").fetchone()[0] == 1
    assert len(attempts) == 2  # The snapshot changed once. Only local parsing repeats.


def test_failed_ack_is_never_replayed(queue, isolated, monkeypatch, capsys):
    observe(isolated)
    observe(isolated+60, posting(2, None))
    sent = []

    def send(text):
        sent.append(text)
        raise OSError("private diagnostic")

    monkeypatch.setattr(monitor_delivery, "deliver", send)
    assert monitor.deliver_one({}) == "failed"
    assert monitor.deliver_one({}) is None
    assert len(sent) == 1
    assert monitor.status_report()["sources"][0]["uncertain"] == 1
    log = capsys.readouterr().out
    assert "stage=dispatch error=OSError" in log and "private diagnostic" not in log


def test_studio_lock_does_not_discard_snapshot(monkeypatch, capsys):
    def busy(*_):
        raise busy_error()

    monkeypatch.setattr(monitor, "_fetch", sample(posting(1, None)))
    monkeypatch.setattr(monitor, "prepare_observation", busy)
    assert monitor.run(monitor.Settings((SRC,), "preview", True), once=True) == 1
    assert monitor.status_report()["sources"][0]["last_ok"]
    assert f"stage=studio board={KEY}" in capsys.readouterr().out


@pytest.mark.skipif(find_spec("crawl4ai") is None, reason="Optional CSS extractor")
def test_custom_page_through_monitor_queue_and_catalog(queue, isolated, monkeypatch):
    page = crawl_pages.load_pages(ROOT / "examples/crawl-pages.example.json")["page:mozilla"]
    source = monitor.Source("page:mozilla", "Mozilla", 3600, page)
    state.start(queue, monitor.Settings((source,), "telegram", True), isolated)
    monkeypatch.setattr(crawl_pages, "_resolve", lambda _: "192.0.2.1")
    items = [1]

    async def page_html(*_):
        rows = "".join(f'<tr class="position"><td class="title"><a href="/jobs/{i}">'
                       'Software Engineer I</a></td><td class="location">Bengaluru, India</td></tr>'
                       for i in items)
        return f'<html><body><table id="listings-positions">{rows}</table></body></html>'

    monkeypatch.setattr(crawl_pages, "_fetch", page_html)
    priority_prepare.MASTER.write_text("Example Engineer\nExperience\n- Built Python services.")
    assert not monitor.poll(source, True, clock=lambda: isolated).failed
    assert state.reserve(queue, isolated) is None
    items.extend([2, 3])
    observed = monitor.poll(source, True, clock=lambda: isolated+3600)
    assert not observed.failed
    assert monitor.prepare_observation(source, observed)
    assert monitor.status_report()["sources"][0]["pending"] == 2
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM resume_versions").fetchone()[0] == 0


def test_alert_can_arrive_while_studio_is_still_busy(queue, isolated, monkeypatch):
    observe(isolated)
    stop, drafting, accepted = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def slow_studio(source, observation):
        drafting.set()
        assert accepted.wait(8), "notification was blocked by draft generation"
        stop.set()
        return True

    def send(text):
        assert drafting.wait(8), "Studio was blocked by Telegram delivery"
        calls.append(text)
        accepted.set()
        return monitor_delivery.Delivery("accepted")

    monkeypatch.setattr(monitor, "_fetch", sample(posting(82, int(time.time()))))
    monkeypatch.setattr(monitor, "prepare_observation", slow_studio)
    monkeypatch.setattr(monitor_delivery, "deliver", send)
    timer = threading.Timer(12, stop.set)
    timer.start()
    try:
        assert monitor.run(CFG, stop=stop) == 0
    finally:
        timer.cancel()
    assert len(calls) == 1 and "/jobs/82" in calls[0]
    assert monitor.status_report()["recent"][0]["state"] == "sent"
