"""A phone alert needs the same location and eligibility evidence as the catalog."""
from contextlib import closing
import json
import time

import pytest

from jobfinder import (alert_policy, config, market, monitor, monitor_delivery, monitor_state as state,
                       priority_prepare, store, watch)

KEY = "greenhouse:hackerrank"
SRC = monitor.Source(KEY, "HackerRank", 60)
CFG = monitor.Settings((SRC,), "telegram", True)
BROAD = monitor.Settings((SRC,), "telegram", True, "bengaluru_tech")
JD = "Develop Python services. Minimum 0 years of experience."


def posting(i, now, location="Bengaluru, India", jd=JD, title="Software Engineer I"):
    return dict(id=i, absolute_url=f"https://boards.greenhouse.io/hackerrank/jobs/{i}",
                title=title, location={"name": location}, content=jd,
                first_published=watch._stamp(now - 10))


def observe(now, *jobs, scope="profile"):
    def fetch(source, raw):
        return watch.snapshot(source.board, get=lambda _: {"jobs": list(jobs)}, capture=raw)
    return monitor.poll(SRC, True, fetch=fetch, clock=lambda: now, scope=scope)


def preferences(**values):
    path = config.ROOT / "private" / "search-profile.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(values), encoding="utf-8")


def row_state(db, i):
    return db.execute("SELECT state FROM priority_posts WHERE ident=?", (f"id:{i}",)).fetchone()[0]


@pytest.fixture
def sent(monkeypatch):
    messages = []
    monkeypatch.setattr(monitor_delivery, "deliver",
                        lambda text: messages.append(text) or monitor_delivery.Delivery("accepted"))
    return messages


@pytest.fixture
def start(tmp_path, monkeypatch):
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.db")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(priority_prepare, "MASTER", tmp_path / "master.txt")
    return int(time.time()) - 1000


@pytest.fixture
def db(start):
    with closing(state.connect()) as conn:
        state.start(conn, CFG, start)
        yield conn


def deliver(db, now):
    return state.dispatch(db, now, market.load_evidence(), clock=lambda: now)


@pytest.mark.parametrize("location,jd,alerts", [
    ("Bengaluru, India", JD, 1),
    ("Remote, India", JD, 1),
    ("Remote", "Candidates must reside in India. " + JD, 1),
    ("Bengaluru, India", "Develop Python services.", 1),  # Experience unknown, location known.
    ("Remote, US residents only", JD, 0),
    ("Remote", "Candidates must reside in the United States. " + JD, 0),
    ("Berlin, Germany", JD, 0),
    ("Hyderabad, India", JD, 0),  # The default search is Bengaluru plus remote.
    ("Remote", JD, 0),
    ("Remote, Worldwide", JD, 0),
])
def test_only_supported_locations_interrupt_the_owner(db, start, sent, location, jd, alerts):
    old, new = posting(1, start), posting(2, start + 60, location, jd)
    observe(start, old)
    for at in (60, 120, 180):  # Repeated scans cannot add alerts.
        observe(start + at, old, new)
        deliver(db, start + at + 2)
    assert len(sent) == alerts


def test_definite_experience_shortfall_is_not_an_alert(db, start, sent):
    preferences(years_experience_start=f"{time.gmtime().tm_year - 1}-01-01")
    observe(start, posting(1, start))
    observe(start + 60, posting(2, start + 60, jd="Minimum 8 years of experience."))
    assert deliver(db, start + 62) is None and not sent


def test_restricted_job_stays_in_all_jobs_with_its_reason(db, start, sent):
    observe(start, posting(1, start))
    seen = observe(start + 60, posting(2, start + 60, "Remote, US residents only"))
    assert monitor.prepare_observation(SRC, seen)
    with store.session() as jobs:
        assert [r[0] for r in jobs.execute("SELECT location FROM market_catalog")] == [
            "Remote, US residents only"]
        [saved] = jobs.execute("SELECT eligibility,eligibility_reasons FROM jobs").fetchall()
        assert saved[0] == "rejected" and "restricted" in saved[1]
    report = monitor.status_report()
    assert report["sources"][0]["pending"] == 0
    assert [r["state"] for r in report["recent"]] == ["screened"]
    assert not sent


def test_same_id_moving_to_india_alerts_once(db, start, sent):
    observe(start, posting(1, start))
    observe(start + 60, posting(2, start + 60, "Remote, US residents only"))
    assert deliver(db, start + 62) is None
    for at in (120, 180):
        observe(start + at, posting(2, start + 60, "Bengaluru, India"))
        deliver(db, start + at + 2)
    assert len(sent) == 1 and "Bengaluru" in sent[0]


def test_same_id_moving_to_india_updates_one_catalog_job(db, start, sent):
    observe(start, posting(1, start))
    for at, location, verdict in ((60, "Remote, US residents only", "rejected"),
                                  (120, "Bengaluru, India", "eligible")):
        seen = observe(start + at, posting(2, start + 60, location))
        assert monitor.prepare_observation(SRC, seen)
        with store.session() as jobs:
            assert [r[0] for r in jobs.execute("SELECT eligibility FROM jobs")] == [verdict]
            assert jobs.execute("SELECT count(*) FROM applications").fetchone()[0] == 0


def test_another_indian_city_alerts_once_the_owner_adds_it(db, start, sent):
    preferences(locations=["Bengaluru", "Hyderabad", "Remote"])
    observe(start, posting(1, start))
    observe(start + 60, posting(2, start + 60, "Hyderabad, India"))
    assert deliver(db, start + 62) == "accepted"


def test_eligibility_error_fails_one_board_and_keeps_its_snapshot(db, start, sent, monkeypatch):
    observe(start, posting(1, start))
    monkeypatch.setattr(alert_policy, "allows", lambda *_: 1 / 0)
    assert observe(start + 60, posting(1, start), posting(2, start + 60)).failed
    assert [r[0] for r in db.execute("SELECT ident FROM priority_posts WHERE live=1")] == ["id:1"]
    assert monitor.status_report()["sources"][0]["failures"] == 1


def test_queued_job_that_becomes_restricted_is_withdrawn(db, start, sent):
    observe(start, posting(1, start))
    observe(start + 60, posting(2, start + 60))
    assert row_state(db, 2) == "ready"
    observe(start + 120, posting(2, start + 60, "Remote, US residents only"))
    assert deliver(db, start + 122) is None and not sent


def test_changed_preferences_are_rechecked_just_before_dispatch(db, start, sent):
    observe(start, posting(1, start))
    observe(start + 60, posting(2, start + 60))
    preferences(target_titles=["Software Engineer"], locations=["Berlin"])
    assert deliver(db, start + 62) is None
    observe(start + 120, posting(2, start + 60))
    assert deliver(db, start + 122) is None and not sent
    assert row_state(db, 2) == "screened"


def test_dispatch_keeps_a_job_whose_description_settled_the_location(db, start, sent):
    """Stored rows have no description, so a missing fact alone cannot withdraw one."""
    observe(start, posting(1, start))
    observe(start + 60, posting(2, start + 60, "Remote", "Candidates must reside in India. " + JD))
    assert deliver(db, start + 62) == "accepted"


def test_restart_keeps_a_decision_made_with_the_full_description(db, start, sent):
    remote = posting(2, start + 60, "Remote", "Candidates must reside in India. " + JD)
    observe(start, posting(1, start))
    observe(start + 60, remote)
    state.start(db, CFG, start + 61)
    assert deliver(db, start + 62) == "accepted"
    observe(start + 120, remote)
    assert deliver(db, start + 122) is None and len(sent) == 1


def test_restart_withdraws_restricted_jobs_queued_by_an_older_release(db, start, sent):
    observe(start, posting(1, start))
    observe(start + 60, posting(2, start + 60, "Remote, US residents only"))
    with db:
        db.execute("UPDATE priority_posts SET state='ready' WHERE ident='id:2'")
    state.start(db, CFG, start + 61)
    assert deliver(db, start + 62) is None
    observe(start + 120, posting(2, start + 60, "Remote, US residents only"))
    assert deliver(db, start + 122) is None and not sent
    assert row_state(db, 2) == "screened"


def test_broad_city_scope_keeps_its_own_filter(db, start, sent):
    state.start(db, BROAD, start)
    observe(start, posting(1, start), scope="bengaluru_tech")
    observe(start + 60, posting(2, start + 60, title="Senior QA Engineer"), scope="bengaluru_tech")
    assert deliver(db, start + 62) == "accepted"


def test_standalone_watch_uses_the_same_rule(start, tmp_path, monkeypatch):
    original, received, jobs = watch.snapshot, [], [posting(1, start)]
    monkeypatch.setattr(watch, "snapshot", lambda key, *, capture=None: original(
        key, get=lambda _: {"jobs": list(jobs)}, capture=capture))
    monkeypatch.setattr(watch.notify, "configured", lambda _: True)
    monkeypatch.setattr(watch.notify, "send", lambda text, *_: received.append(text) or True)
    args = ["--board", KEY, "--db", str(tmp_path / "standalone.db"), "--interval-minutes", "15",
            "--send"]
    monkeypatch.setattr(watch.time, "time", lambda: start)
    assert watch.main(args) == 0
    jobs += [posting(2, start + 900, "Remote, US residents only"), posting(3, start + 900)]
    monkeypatch.setattr(watch.time, "time", lambda: start + 900)
    assert watch.main(args) == 0
    assert len(received) == 1 and "/jobs/3" in received[0]
