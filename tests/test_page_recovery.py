"""Offline restart, receipt and partial-worker regression tests."""
import asyncio
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import Mock

import pytest

from jobfinder import config, crawl_worker, rendered_sources as crawl, source_watch as watch
from jobfinder.discover import verified_pages


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(watch, "_thread", None)
    base = watch.root()
    base.mkdir(parents=True)
    (base / "enabled").touch()
    return base


def _ago(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def _tick():
    watch.schedule(Event(), dict(enabled=True, interval_minutes=60))
    if watch._thread:
        watch._thread.join(timeout=4)
        assert not watch._thread.is_alive()


def test_checkpoint_checks_each_receipt_and_keeps_cooldowns(local, monkeypatch):
    rows = [
        dict(seed="https://example.org/old", checked_at=_ago(2), trail=[dict(state="Read")]),
        dict(seed="https://example.org/fresh", checked_at=_ago(.5), trail=[dict(state="Read")]),
        dict(seed="https://example.org/blocked", checked_at=_ago(2), trail=[dict(state="Robots disallow")]),
    ]
    crawl._write_lines(local / "pending.jsonl", rows)
    monkeypatch.setattr(watch, "inventory", lambda: {r["seed"]: [] for r in rows})
    fetched = []

    async def inspect(self, seed):
        fetched.append(seed)
        return [dict(url=seed, state="Read")]

    monkeypatch.setattr(watch.review.Review, "inspect", inspect)
    assert asyncio.run(watch.scan())
    assert fetched == [rows[0]["seed"]]
    saved = {r["seed"]: r for r in watch.records(local / "live.jsonl")}
    assert saved[rows[2]["seed"]] == dict(rows[2], deferred=True)
    assert saved[rows[1]["seed"]] == rows[1]


def test_no_duplicate_when_other_process_holds_reservation(local, monkeypatch):
    watch._write(local / "watch-progress.json", dict(state="running", started_at=_ago(.1)))
    called = []

    async def resume(stop):
        called.append("scan")
        return False

    monkeypatch.setattr(watch, "scan", resume)
    with watch.reservation() as acquired:
        assert acquired
        _tick()
        assert called == []
    _tick()
    assert called == ["scan"]


def test_overdue_sweep_clears_orphaned_statuses_before_network_work(local, monkeypatch):
    watch._write(local / "watch-progress.json", dict(state="complete", started_at=_ago(3)))
    watch._write(local / "verification-report.json",
                 dict(state="checking", started_at=_ago(2), finished_at=_ago(5), imported=44))
    watch._write(local / "crawl-status.json", dict(state="rendering", started_at=_ago(2)))
    observed = []

    async def scan(stop):
        observed.append(watch.status())
        return False

    monkeypatch.setattr(watch, "scan", scan)
    _tick()
    assert observed[0]["crawler"]["state"] == "paused"
    assert observed[0]["verification"]["state"] == "deferred"
    assert "imported" not in observed[0]["verification"]
    assert "finished_at" not in observed[0]["verification"]


@pytest.mark.parametrize("stage,expected", [
    ("indexing", ["index", "crawl", "verify"]),
    ("rendering", ["crawl", "verify"]),
    ("checking", ["verify"]),
])
def test_recover_only_interrupted_stages(local, monkeypatch, stage, expected):
    (local / "crawl-enabled").touch()
    watch._write(local / "watch-progress.json",
                 dict(state="indexing" if stage == "indexing" else "complete", started_at=_ago(.25)))
    watch._write(local / "verification-report.json", dict(state="checking"))
    watch._write(local / "crawl-status.json", dict(state="rendering" if stage == "rendering" else "complete"))
    actions = []
    monkeypatch.setattr(watch, "_publish", lambda stop: actions.append("index") or True)
    monkeypatch.setattr(crawl, "refresh", lambda stop: actions.append("crawl"))
    monkeypatch.setattr(watch, "verify_and_ingest", lambda stop: actions.append("verify"))
    _tick()
    assert actions == expected


def test_verification_failure_does_not_relabel_old_counts(local, monkeypatch):
    dest = local / "verification-report.json"
    watch._write(dest, dict(state="imported", imported=31, verified=31, finished_at=_ago(1)))
    observed = []

    def fail(stop=None):
        observed.append(watch.status()["verification"])
        raise ValueError("private page data")

    monkeypatch.setattr(verified_pages, "refresh", fail)
    assert watch.verify_and_ingest() is None
    current = watch.status()["verification"]
    assert observed[0]["state"] == "checking"
    assert current["state"] == "failed" and current["error"] == "ValueError"
    for receipt in (*observed, current):
        assert not set(receipt).intersection({"imported", "verified", "finished_at"})
        assert "private page data" not in str(receipt)
    assert not watch._recovery_stage({"state": "complete"})
    monkeypatch.setattr(watch.time, "time", lambda: current["retry_after"] + 1)
    assert watch._recovery_stage({"state": "complete"}) == "verify"


def test_resume_between_stages_and_do_not_render_after_long_sleep(local, monkeypatch):
    progress = dict(state="complete", started_at=_ago(.4), updated_at=_ago(.2))
    watch._write(local / "verification-report.json", dict(state="imported", started_at=_ago(1.2)))
    assert watch._recovery_stage(progress) == "verify"
    (local / "crawl-enabled").touch()
    watch._write(local / "crawl-status.json", dict(state="complete", checked_at=_ago(1.3)))
    assert watch._recovery_stage(progress) == "crawl"
    watch._write(local / "watch-progress.json", dict(progress, started_at=_ago(5)))
    render, verify = Mock(), Mock()
    monkeypatch.setattr(crawl, "refresh", render)
    monkeypatch.setattr(watch, "verify_and_ingest", verify)
    watch._finish(Event(), crawl=True)
    render.assert_not_called()
    verify.assert_not_called()


def test_partial_browser_exit_reports_safe_class_and_keeps_css(local, monkeypatch):
    (local / "crawl-enabled").touch()
    row = dict(company="Acme", url="https://example.org/jobs", cohort="pilot",
               checked_at=watch._stamp(), file="test", state="Read")
    monkeypatch.setattr(crawl, "prepare", lambda: [row])
    crawl._write_lines(local / "crawl-css.jsonl", [
        dict(row, state="extracted", items=[dict(title="Software Engineer I", href="/jobs/112233")])])
    monkeypatch.setattr(crawl, "_worker", Mock(side_effect=[True, crawl._WorkerExit(60)]))
    receipt = crawl.refresh()
    assert receipt == watch.status()["crawler"]
    assert receipt["state"] == "partial" and receipt["leads"] == 1
    assert receipt["stage"] == "browser" and receipt["error"] == "ImportError"
    assert receipt["browser_incomplete"] == 1 and "retry_after" not in receipt


def test_browser_checkpoint_restored_before_retrying_failed_rows(local, monkeypatch):
    first = dict(company="Acme", url="https://example.org/one", render=True,
                 checked_at=watch._stamp(), file="test", state="Read")
    second = dict(first, url="https://example.org/two")
    cached = dict(second, state="extracted", items=[])
    out = local / "crawl-browser.jsonl"
    crawl._write_lines(local / "crawl-input.jsonl", [first, second])
    crawl._write_lines(out, [dict(first, state="TimeoutError"), cached])
    monkeypatch.setattr(crawl_worker, "_load", lambda base, row: "page")
    observed = []

    class OfflineBrowser:
        async def render(self, url, raw):
            observed.append((url, list(crawl._lines(out))))
            raise TimeoutError()

    asyncio.run(crawl_worker.run(local, None, browser=OfflineBrowser()))
    assert observed == [(first["url"], [cached])]
    assert [r["state"] for r in crawl._lines(out)] == ["extracted", "TimeoutError"]


def test_failed_worker_preserves_published_leads_and_reports_exit(local, monkeypatch):
    (local / "crawl-enabled").touch()
    previous = local / "rendered-leads.jsonl"
    previous.write_text("previous snapshot", encoding="utf8")
    monkeypatch.setattr(crawl, "prepare", lambda: [])
    monkeypatch.setattr(crawl, "_worker", Mock(side_effect=crawl._WorkerExit(1234)))
    assert crawl.refresh() is None
    receipt = watch.status()["crawler"]
    assert receipt["state"] == "failed" and receipt["stage"] == "css"
    assert receipt["exit_code"] == 1234 and receipt["error"] == "WorkerExit"
    assert previous.read_text(encoding="utf8") == "previous snapshot"
    progress = {"state": "complete"}
    watch._write(local / "verification-report.json", dict(state="imported"))
    assert watch._recovery_stage(progress) is None
    monkeypatch.setattr(watch.time, "time", lambda: receipt["retry_after"] + 1)
    assert watch._recovery_stage(progress) == "crawl"


def test_partial_css_keeps_only_unexpired_failed_rows_without_renewal(local):
    one = dict(company="Acme", url="https://example.org/one", cohort="pilot",
               checked_at=watch._stamp(), file="test", state="Read")
    two = dict(one, url="https://example.org/two")
    old = dict(company="Acme", source_url=one["url"], method="css",
               url="https://example.org/jobs/13456", title="Software Engineer", checked_at=_ago(1))
    crawl._write_lines(local / "rendered-leads.jsonl", [
        old, dict(old, url=old["url"] + "1", checked_at=_ago(25)),
        dict(old, url=old["url"] + "2", source_url=two["url"])])
    crawl._write_lines(local / "crawl-css.jsonl", [dict(two, state="extracted", items=[])])
    report = crawl.merge([one, two], local, browser=False)
    assert report["state"] == "partial" and report["css_incomplete"] == 1
    assert list(crawl._lines(local / "rendered-leads.jsonl")) == [old]
