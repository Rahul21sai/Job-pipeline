"""Failures reproduced from the independent pilot review of 14 December 2026."""
from contextlib import closing
import json
import shutil
import sqlite3
import time

import pytest

from jobfinder import (backup, config, monitor, monitor_delivery, monitor_state as state, outage,
                       priority_prepare, store, watch)
from tests.test_alert_policy import CFG, JD, SRC, db, deliver, observe, posting, preferences, sent, start  # noqa: F401

EIGHT = "Develop Python services. Minimum 8 years of experience."


def junior():
    preferences(years_experience_start=f"{time.gmtime().tm_year - 1}-01-01")


def poll(start, at, *jobs):  # noqa: F811
    return observe(start + at, posting(1, start), *jobs)


def edited(job, **changes):
    return {**job, **changes}


def test_minimum_in_the_title_blocks_the_alert(db, start, sent):  # noqa: F811
    junior()
    poll(start, 0)
    poll(start, 60, posting(2, start + 60, title="Software Engineer (8+ years of experience)",
                            jd="Develop Python services."))
    assert deliver(db, start + 62) is None and not sent


def test_contract_role_from_structured_fields_blocks_the_alert(db, start, sent):  # noqa: F811
    from jobfinder import alert_policy
    from jobfinder.discover.base import JobPosting
    from jobfinder.profile import load_profile
    role = dict(source="lever:paytm", company="Paytm", title="Software Engineer I",
                location="Bengaluru", description=JD)
    assert alert_policy.allows(JobPosting(**role), load_profile())
    assert not alert_policy.allows(JobPosting(**role, employment_type="Fixed-term"), load_profile())


def test_profile_change_while_queued_waits_for_a_full_check(db, start, sent):  # noqa: F811
    preferences(years_experience_start="2010-01-01")
    job = posting(2, start + 60, jd=EIGHT)
    poll(start, 0)
    poll(start, 60, job)
    junior()
    assert deliver(db, start + 62) is None
    poll(start, 120, job)
    assert deliver(db, start + 122) is None and not sent


def test_retry_after_an_edit_uses_the_edited_job(db, start, sent, monkeypatch):  # noqa: F811
    junior()
    job = posting(2, start + 60)
    poll(start, 0)
    poll(start, 60, job)

    def defer(_):
        poll(start, 120, edited(job, content=EIGHT))  # The job changes during the attempt.
        return monitor_delivery.Delivery("deferred")

    monkeypatch.setattr(monitor_delivery, "deliver", defer)
    assert deliver(db, start + 62) == "deferred"
    monkeypatch.setattr(monitor_delivery, "deliver",
                        lambda text: sent.append(text) or monitor_delivery.Delivery("accepted"))
    for at in (160, 220):
        assert deliver(db, start + at) is None
        poll(start, at + 20, edited(job, content=EIGHT))
    assert not sent


def test_restart_never_sends_an_unchecked_queue(db, start, sent):  # noqa: F811
    junior()
    job = posting(2, start + 60, jd=EIGHT)
    poll(start, 0)
    poll(start, 60, job)
    with db:  # An older release queued this job by title alone.
        db.execute("UPDATE priority_posts SET state='ready' WHERE ident='id:2'")
    state.start(db, CFG, start + 61)
    assert deliver(db, start + 62) is None
    poll(start, 120, job)
    assert deliver(db, start + 122) is None and not sent


@pytest.mark.parametrize("jd,alerts", [(EIGHT, 0), (JD, 1)])
def test_malformed_timestamp_keeps_the_description(db, start, sent, jd, alerts):  # noqa: F811
    junior()
    poll(start, 0)
    poll(start, 60, edited(posting(2, start + 60, jd=jd), updated_at=1_797_000_000))
    deliver(db, start + 62)
    assert len(sent) == alerts


def test_unreadable_posting_is_held(db, start, sent, monkeypatch):  # noqa: F811
    poll(start, 0)
    monkeypatch.setattr(priority_prepare, "_posting", lambda *_: (_ for _ in ()).throw(ValueError()))
    poll(start, 60, posting(2, start + 60))
    assert deliver(db, start + 62) is None and not sent


def test_wider_locations_update_the_saved_job_and_alert_once(db, start, sent):  # noqa: F811
    preferences(locations=["Bengaluru", "Remote"])
    job = posting(2, start + 60, "Hyderabad, India")
    poll(start, 0)
    assert monitor.prepare_observation(SRC, poll(start, 60, job))
    preferences(locations=["Bengaluru", "Hyderabad", "Remote"])
    assert monitor.prepare_observation(SRC, poll(start, 120, job))
    with store.session() as jobs:
        assert [r[0] for r in jobs.execute("SELECT eligibility FROM jobs")] == ["eligible"]
    for at in (122, 182):
        deliver(db, start + at)
        poll(start, at + 58, job)
    assert len(sent) == 1


def test_added_title_alerts_once_for_a_recent_job(db, start, sent):  # noqa: F811
    preferences(target_titles=["Backend Developer"])
    job = posting(2, start + 60, title="Platform Engineer")
    poll(start, 0)
    poll(start, 60, job)
    preferences(target_titles=["Backend Developer", "Platform Engineer"])
    for at in (120, 180):
        poll(start, at, job)
        deliver(db, start + at + 2)
    assert len(sent) == 1


@pytest.fixture
def saved(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "data").mkdir(parents=True)
    (root / "private" / "nested").mkdir(parents=True)
    (root / "output").mkdir()
    (root / "output" / "resume.pdf").write_bytes(b"%PDF-1")
    (root / "private" / "monitor.json").write_text('{"delivery": "telegram"}')
    (root / "private" / "z-last.txt").write_text("private")
    (root / "private" / "nested" / ".env").write_text("TOKEN=secret")
    (root / "private" / "nested" / "manifest.json").write_text("{}")
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setattr(config, "DB_PATH", root / "data" / "jobfinder.db")
    monkeypatch.setattr(watch, "STATE", root / "data" / "priority-watch.db")
    with store.session() as conn:
        conn.execute("INSERT INTO applications(company,role,pdf_path,created_at,updated_at) "
                     "VALUES('Example','Engineer',?,'2026-12-13','2026-12-13')",
                     (str(root / "output" / "resume.pdf"),))
    with closing(state.connect()) as conn, conn:
        watch._init(conn)
    return backup.create(tmp_path / "safe")


@pytest.mark.parametrize("step", range(1, 9))
def test_interrupted_restore_never_leaves_alerts_on(saved, tmp_path, monkeypatch, step):
    target, calls = tmp_path / "fresh", []

    def fail_at(original):
        def call(*args, **kwargs):
            calls.append(1)
            if len(calls) == step:
                raise OSError("disk full")
            return original(*args, **kwargs)
        return call

    monkeypatch.setattr(shutil, "copy2", fail_at(shutil.copy2))
    monkeypatch.setattr(backup.os, "replace", fail_at(backup.os.replace))
    failed = backup.main(["restore", str(saved), "--into", str(target)])
    monkeypatch.undo()
    settings = target / "private" / "monitor.json"
    if failed:
        assert not settings.exists()
        assert not [p for p in target.rglob("*") if p.is_file()]
    else:
        assert json.loads(settings.read_text())["delivery"] == "preview"


@pytest.mark.parametrize("existing", ["private/monitor.json", "private/other.txt", "data/jobfinder.db",
                                      "data/priority-watch.db-wal", "output/other.pdf"])
def test_restore_refuses_any_existing_private_data(saved, tmp_path, existing):
    (saved / "private" / "monitor.json").unlink()  # A backup may have no monitor settings.
    manifest = json.loads((saved / "manifest.json").read_text())
    manifest["files"].pop("private/monitor.json")
    (saved / "manifest.json").write_text(json.dumps(manifest))
    target = tmp_path / "used"
    (target / existing).parent.mkdir(parents=True)
    (target / existing).write_text("keep me")
    assert backup.main(["restore", str(saved), "--into", str(target)]) == 1
    assert [p.read_text() for p in target.rglob("*") if p.is_file()] == ["keep me"]


def test_restore_file_policy_and_moved_paths(saved, tmp_path):
    assert not (saved / "private" / "nested" / ".env").exists()
    target = tmp_path / "fresh"
    backup.restore(saved, target)
    assert (target / "private" / "nested" / "manifest.json").read_text() == "{}"
    with closing(sqlite3.connect(target / "data" / "jobfinder.db")) as conn:
        [path] = conn.execute("SELECT pdf_path FROM applications").fetchone()
    assert path == str(target.resolve() / "output" / "resume.pdf")


def test_future_success_is_not_current(db, start):  # noqa: F811
    poll(start, 0)
    now = int(time.time())
    for last, current in ((now - 20, True), (now + watch.DAY, False), (now - 2000, False)):
        with db:
            db.execute("UPDATE priority_boards SET last_ok=?", (last,))
        assert outage.feeds_current(db, now) is current


@pytest.mark.parametrize("ahead", [3600, 400 * watch.DAY])
def test_clock_rollback_does_not_stop_checks(db, start, monkeypatch, ahead):  # noqa: F811
    now = int(time.time())
    with db:
        db.execute("INSERT INTO priority_boards VALUES(?,?,?)", (SRC.board, now + ahead, now + ahead + 60))
    checks = []
    monkeypatch.setattr(monitor, "_fetch", lambda source, raw: checks.append(1) or {})
    assert monitor.run(monitor.Settings((SRC,), "preview", False), once=True) == 0
    assert checks and db.execute("SELECT last_ok FROM priority_boards").fetchone()[0] < now + 60


def test_bad_outage_address_does_not_break_the_settings_screen(tmp_path, monkeypatch):
    monkeypatch.setenv(outage.KEY, "http://bad")
    assert monitor.settings_from_options(tmp_path, {}, preview=True).delivery == "preview"
    with pytest.raises(ValueError, match="https"):
        monitor.load_settings(tmp_path, preview=True)


def test_restore_turns_preview_on_before_anything_else(saved, tmp_path, monkeypatch):
    """A killed process cannot undo its work, so the order itself must be safe."""
    moved, original = [], backup.os.replace
    target = (tmp_path / "fresh").resolve()
    monkeypatch.setattr(backup.os, "replace", lambda a, b: moved.append(str(b)) or original(a, b))
    backup.restore(saved, target)
    names = [name.removeprefix(str(target)).replace("\\", "/").strip("/") for name in moved]
    assert names[0] == "private/monitor.json"
    assert {"data/jobfinder.db", "data/priority-watch.db"} == set(names[-2:])


def test_shortened_description_can_still_block_an_alert():
    """For you ignores a shortened text. An alert must not ignore a stated exclusion."""
    from jobfinder import alert_policy
    from jobfinder.discover.base import JobPosting
    from jobfinder.profile import load_profile
    role = dict(source="greenhouse:stripe", company="Stripe", title="Software Engineer I",
                location="Bengaluru", description_is_summary=True)
    allowed = [alert_policy.allows(JobPosting(**role, description=text), load_profile())
               for text in ("Develop services.", "This is a fixed-term contract role.")]
    assert allowed == [True, False]
