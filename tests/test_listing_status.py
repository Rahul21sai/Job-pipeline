"""A job the employer removed must leave every active list, then return if it is relisted."""
from contextlib import closing
import sqlite3
import time

from fastapi import HTTPException
import pytest

from jobfinder import catalog, monitor, monitor_state as state, outage, store, watch
from jobfinder import resume_workspace as studio
from jobfinder.discover import ats_boards
from tests.test_alert_policy import SRC, db, observe, posting, start  # noqa: F401

OPTIONS = dict(q="", role_family="", experience="", work_mode="", location="", limit=20, offset=0)


def shown(view):
    return [(job["title"], job["status"]) for job in catalog.catalog_jobs(view=view, **OPTIONS)["jobs"]]


@pytest.fixture
def saved(db, start):  # noqa: F811
    observe(start, posting(1, start))
    job = posting(2, start + 60)
    assert monitor.prepare_observation(SRC, observe(start + 60, posting(1, start), job))
    assert shown("for_you") == [("Software Engineer I", "captured")]
    return job


def active():
    with store.session() as jobs:
        return jobs.execute(f"SELECT count(*) FROM jobs WHERE {store.active_job_sql()}").fetchone()[0]


def test_two_complete_misses_remove_the_job_until_it_returns(saved, start):  # noqa: F811
    observe(start + 120, posting(1, start))
    assert shown("for_you") and active() == 1  # One miss can be a glitch.
    observe(start + 180, posting(1, start))
    assert shown("for_you") == [] and active() == 0
    assert shown("all") == [("Software Engineer I", "delisted")]
    observe(start + 240, posting(1, start), saved)
    assert shown("for_you") == [("Software Engineer I", "captured")] and active() == 1


def test_failed_checks_never_count_as_a_miss(saved, start):  # noqa: F811
    observe(start + 120, posting(1, start))
    for at in (180, 400, 900):
        bad = posting(3, start)
        assert observe(start + at, bad, bad).failed
    assert shown("for_you") and active() == 1


def test_removal_during_a_long_gap_is_still_found(saved, start):  # noqa: F811
    for at in (3 * watch.DAY, 3 * watch.DAY + 60):
        observe(start + at, posting(1, start))
    assert shown("for_you") == []


def test_only_the_checked_board_is_affected(saved, start):  # noqa: F811
    with store.session() as jobs:
        jobs.execute("UPDATE jobs SET source='greenhouse:groww'")
        jobs.execute("UPDATE market_catalog SET source='greenhouse:groww'")
    for at in (120, 180):
        observe(start + at, posting(1, start))
    assert shown("for_you")


def test_a_later_broad_scan_restores_the_job(saved, start):  # noqa: F811
    for at in (120, 180):
        observe(start + at, posting(1, start))
    [seen] = ats_boards.greenhouse("hackerrank", "HackerRank", get_json=lambda _: {"jobs": [saved]})
    with store.session() as jobs:
        store.upsert_job(jobs, seen)
        store.save_market_catalog(jobs, [seen], personal_fingerprints=set())
    assert shown("for_you")


def test_removed_job_blocks_approval_and_keeps_the_draft(saved, start):  # noqa: F811
    key = catalog.catalog_jobs(view="all", **OPTIONS)["jobs"][0]["id"]
    master = "Example Engineer\nExperience\n- Built Python services."
    version = studio._prepare(studio.Prepare(job=key, master=master, jd="Python services."))
    for at in (120, 180):
        observe(start + at, posting(1, start))
    with pytest.raises(HTTPException, match="no longer listed") as error:
        studio._approve(version["id"], True)
    assert error.value.status_code == 409
    observe(start + 240, posting(1, start), saved)
    assert studio._approve(version["id"], True)["approved_at"]
    for at in (300, 360):
        observe(start + at, posting(1, start))
    assert studio.download(version["id"], "pdf").status_code == 200  # The approved file stays.


def test_busy_jobs_database_does_not_fail_the_check(saved, start, monkeypatch):  # noqa: F811
    monkeypatch.setattr(store, "sync_listings", lambda *_: (_ for _ in ()).throw(sqlite3.OperationalError()))
    assert not observe(start + 120, posting(1, start)).failed


@pytest.mark.parametrize("raw,kept", [("R0041642", "R0041642"), ("See Opening ID", ""), (None, ""), (12, "12")])
def test_requisition_is_display_only(db, start, raw, kept):  # noqa: F811
    jobs = [{**posting(i, start + 60), "requisition_id": raw} for i in (2, 3)]
    observe(start, posting(1, start))
    assert monitor.prepare_observation(SRC, observe(start + 60, posting(1, start), *jobs))
    found = catalog.catalog_jobs(view="all", **OPTIONS)["jobs"]
    assert len(found) == 2  # A shared requisition never merges or disputes two postings.
    assert {job["requisition_id"] for job in found} == {kept}
    assert not any(job["identity_review"] for job in found)


def test_existing_database_gains_the_new_fields(tmp_path):
    path = tmp_path / "old.db"
    with closing(store.connect(path)) as conn:
        for table in ("jobs", "market_catalog"):
            for column in ("missing_since", "delisted_at", "requisition_id"):
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        conn.commit()
    for _ in range(2):
        with closing(store.connect(path)) as conn:
            assert {"missing_since", "delisted_at", "requisition_id"} <= store._table_columns(conn, "jobs")


def test_status_screen_shows_the_last_outside_signal(db, start, monkeypatch):  # noqa: F811
    from jobfinder.monitor_ui import _snapshot
    assert "Outside warning" in _snapshot(monitor.status_report())
    assert monitor.status_report()["signal"] == {"enabled": False, "attempted": None, "result": None,
                                                 "accepted": None}
    monkeypatch.setenv(outage.KEY, "https://check.example/private-value")
    state.start(db, monitor.Settings((SRC,), "preview", False, outage=True), start)
    observe(int(time.time()), posting(1, start))
    for accepted, result in ((True, "sent"), (False, "failed")):
        monkeypatch.setattr(outage, "signal", lambda _, accepted=accepted: accepted)
        assert outage.tick() == result
    report = monitor.status_report()["signal"]
    assert report["enabled"] and report["result"] == "failed" and report["accepted"]
    page = _snapshot(monitor.status_report())
    assert "Last attempt failed" in page and "private-value" not in page
