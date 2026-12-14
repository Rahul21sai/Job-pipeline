"""Preserve the original pilot acceptance checks across releases. Synthetic data only."""

import json
import socket
import time
from contextlib import closing
from datetime import date
from unittest.mock import patch

import pytest

with patch("dotenv.dotenv_values", return_value={}), patch("dotenv.load_dotenv"):
    from jobfinder import (
        alert_policy,
        backup,
        catalog,
        config,
        connector_vault,
        eligibility,
        monitor,
        outage,
        priority_prepare,
        profile,
        store,
        watch,
    )
    from jobfinder import monitor_delivery as md
    from jobfinder import monitor_state as ms

S = monitor.Source("greenhouse:example", "Example", 60)
NOW = int(time.time()) - 600
NEW = f"{date.today().year - 1}-01-01"
EXPERIENCED = f"{date.today().year - 10}-01-01"
cfg = monitor.Settings((S,), "telegram", True, change_alerts=True)


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def deny(*args, **kwargs):
        raise AssertionError("No outbound requests in pilot tests")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    monkeypatch.setattr(md, "deliver", deny)
    monkeypatch.setattr(outage, "signal", deny)
    for key in ("JF_HOSTED", "JF_OUTAGE_URL", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(key, raising=False)
    root = tmp_path / "local"
    (root / "data").mkdir(parents=True)
    (root / "private").mkdir()
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setattr(config, "DB_PATH", root / "data" / "jobfinder.db")
    monkeypatch.setattr(config, "DEFAULT_MASTER_TEX", str(root / "missing.tex"))
    monkeypatch.setattr(config, "OUTPUT_DIR", root / "output")
    monkeypatch.setattr(
        priority_prepare, "MASTER", root / "private" / "priority-master.txt"
    )
    monkeypatch.setattr(watch, "STATE", root / "data" / "priority-watch.db")
    monkeypatch.setattr(connector_vault, "directory", lambda: tmp_path / "accounts")


@pytest.fixture
def scenario(monkeypatch):
    sent = []
    monkeypatch.setattr(
        md, "deliver", lambda txt: sent.append(txt) or md.Delivery("accepted")
    )
    with closing(ms.connect()) as db:
        ms.start(db, cfg, NOW)
        poll(0)
        yield db, sent


def post(
    i=2,
    loc="Bengaluru, India",
    text="Develop Python services. Minimum 0 years of experience.",
    title="Software Engineer I",
    **extra,
):
    return dict(
        id=i,
        absolute_url=f"https://boards.greenhouse.io/example/jobs/{i}",
        title=title,
        location={"name": loc},
        content=text,
        first_published=watch._stamp(NOW + 55 if i != 1 else NOW - 100),
        **extra,
    )


def pref(
    loc=("Bengaluru", "Remote"),
    titles=("Software Engineer", "AI Engineer"),
    years=NEW,
):
    (config.ROOT / "private").mkdir(exist_ok=True)
    (config.ROOT / "private" / "search-profile.json").write_text(
        json.dumps(
            {"locations": loc, "target_titles": titles, "years_experience_start": years}
        )
    )


def poll(offset, *jobs):
    def fake(s, raw):
        return watch.snapshot(
            s.board, get=lambda _: {"jobs": [post(1), *jobs]}, capture=raw
        )

    return monitor.poll(S, True, fetch=fake, clock=lambda: NOW + offset, notify=True)


def send(db, t):
    return ms.dispatch(db, NOW + t, {}, clock=lambda: NOW + t)


def stage(db, i=2):
    return db.execute(
        "select state from priority_posts where ident=?", ("id:" + str(i),)
    ).fetchone()[0]


def check(job):
    posting = priority_prepare._posting(
        S.board,
        S.company,
        job,
        {"title": job["title"], "url": job["absolute_url"], "deadline": None},
    )
    owner = profile.load_profile()
    return eligibility.assess(
        posting, owner, config.ELIGIBILITY
    ).bucket, alert_policy.allows(posting, owner)


def test_supported_india_roles_and_foreign_restrictions(scenario):
    db, sent = scenario
    jobs = [
        post(2, title="AI Engineer", loc="Remote, India"),
        post(3, title="Agentic AI Engineer"),
        post(4, title="Machine Learning Engineer"),
        post(5, title="SDET"),
        post(6, loc="Remote, US residents only"),
        post(7, loc="Berlin, Germany"),
        post(8, loc="Remote"),
        post(9, loc="Remote, worldwide"),
        post(10, loc="Hyderabad, India"),
        post(11),
        post(12, loc="Remote, India"),
        post(13, loc="Remote, India"),
        post(14, title="QA Engineer"),
    ]
    poll(60, *jobs)
    assert [i for i in range(2, 15) if stage(db, i) == "ready"] == [2, 3, 4, 11, 12, 13]
    assert [i for i in range(2, 15) if stage(db, i) == "screened"] == [6, 7, 8, 9, 10]
    assert [i for i in range(2, 15) if stage(db, i) == "non_target"] == [5, 14]
    for t in range(61, 110, 3):
        send(db, t)
    assert len(sent) == 6
    poll(120, *jobs)
    assert send(db, 123) is None


def test_narrow_titles_before_dispatch(scenario):
    db, _sent = scenario
    pref()
    poll(60, post())
    pref(titles=["AI Engineer"])
    assert send(db, 62) is None and stage(db) == "screened"


def test_rejected_title_minimum_cannot_interrupt(scenario):
    db, _sent = scenario
    pref(years=NEW)
    job = post(
        title="Software Engineer I - 8+ years of experience",
        text="Develop Python services.",
    )
    ob = poll(60, job)
    assert monitor.prepare_observation(S, ob)
    assert (
        catalog.catalog_jobs(
            view="for_you",
            q="",
            role_family="",
            experience="",
            work_mode="",
            location="",
            limit=20,
            offset=0,
        )["total"]
        == 0
    )
    assert send(db, 62) is None


def test_profile_start_date_change_before_send(scenario):
    db, _sent = scenario
    pref(years=EXPERIENCED)
    job = post(text="Minimum 8 years of experience.")
    poll(60, job)
    assert stage(db) == "ready"
    pref(years=NEW)
    assert check(job) == ("rejected", False)
    assert send(db, 63) is None


def test_race_retry_after_job_changed_during_send(scenario):
    db, sent = scenario
    pref()
    poll(60, post())
    revised = post(text="Minimum 8 years of experience.")
    assert check(revised) == ("rejected", False)

    def refusal(txt):
        poll(120, revised)
        return md.Delivery("deferred", 30)

    md.deliver = refusal
    assert ms.dispatch(db, NOW + 119, {}, clock=lambda: NOW + 121) == "deferred"
    md.deliver = lambda txt: sent.append(txt) or md.Delivery("accepted")
    assert send(db, 152) is None


def test_older_release_pending_before_fresh_check(scenario):
    db, _sent = scenario
    pref(years=NEW)
    job = post(text="Minimum 8 years of experience.")
    poll(60, job)
    assert stage(db) == "screened"
    with db:
        db.execute("UPDATE priority_posts SET state='ready' WHERE ident='id:2'")
    ms.start(db, cfg, NOW + 61)
    assert send(db, 62) is None


def test_malformed_timestamp_does_not_erase_eligibility(scenario):
    db, _sent = scenario
    pref()
    good = post(text="Minimum 8 years of experience.")
    malformed = post(i=3, text="Minimum 8 years of experience.", updated_at=1763001234)
    poll(60, good, malformed)
    assert send(db, 62) is None


def test_revised_profile_refreshes_capture(scenario):
    db, _sent = scenario
    pref()
    job = post(loc="Hyderabad, India")
    assert monitor.prepare_observation(S, poll(60, job))
    pref(loc=["Bengaluru", "Hyderabad", "Remote"])
    ob = poll(120, job)
    assert check(job) == ("eligible", True)
    assert send(db, 122) == "accepted"
    assert monitor.prepare_observation(S, ob)
    with store.session() as jobs:
        assert jobs.execute("SELECT eligibility FROM jobs").fetchone()[0] == "eligible"


def test_change_eligibility_is_distinct_edited_event(scenario):
    db, sent = scenario
    pref()
    poll(60, post())
    assert send(db, 62) == "accepted"
    poll(120, post(loc="Remote, US residents only"))
    assert send(db, 122) == "accepted"
    assert len(sent) == 2 and sent[1].startswith("Edited")
    assert (
        db.execute(
            "SELECT count(*) FROM monitor_receipts WHERE accepted_at IS NOT NULL"
        ).fetchone()[0]
        == 1
    )


def test_title_preferences_reconsider_previously_excluded_posting(scenario):
    db, _sent = scenario
    pref(titles=["AI Engineer"])
    poll(60, post())
    assert stage(db) == "non_target"
    pref(titles=["AI Engineer", "Software Engineer"])
    poll(120, post())
    assert check(post()) == ("eligible", True)
    assert send(db, 122) == "accepted"


def backup_fixture(tmp_path, include_settings=True):
    if include_settings:
        (config.ROOT / "private" / "monitor.json").write_text(
            '{"delivery":"telegram","prepare":true}'
        )
    priority_prepare.MASTER.write_text("Synthetic example")
    with store.session() as db:
        db.execute(
            "INSERT INTO applications(company,role,created_at,updated_at) VALUES ('Example','Engineer','2026-12-13','2026-12-13')"
        )
    with closing(ms.connect()) as db, db:
        ms.start(db, cfg, NOW)
    return backup.create(tmp_path / "copies")


def test_successful_restore_sets_preview(tmp_path):
    snapshot = backup_fixture(tmp_path)
    target = tmp_path / "recovery"
    backup.restore(snapshot, target)
    assert (
        json.loads((target / "private" / "monitor.json").read_text())["delivery"]
        == "preview"
    )
    assert (target / "data" / "jobfinder.db").is_file()
    assert (target / "data" / "priority-watch.db").is_file()


def test_interrupted_restore_never_publishes_live_settings(tmp_path, monkeypatch):
    snapshot = backup_fixture(tmp_path)
    target = tmp_path / "recovery"
    original = backup.shutil.copy2

    def interrupt(src, dst, *args, **kwargs):
        result = original(src, dst, *args, **kwargs)
        if str(src).endswith("monitor.json"):
            raise OSError("Simulated disk full after copying settings")
        return result

    monkeypatch.setattr(backup.shutil, "copy2", interrupt)
    with pytest.raises(OSError):
        backup.restore(snapshot, target)
    path = target / "private" / "monitor.json"
    assert not path.exists() or json.loads(path.read_text())["delivery"] == "preview", (
        "A partial restore retained a live delivery setting"
    )


def test_restore_cannot_overwrite_settings_missing_from_backup(tmp_path):
    snapshot = backup_fixture(tmp_path, include_settings=False)
    target = tmp_path / "other"
    settings = target / "private" / "monitor.json"
    settings.parent.mkdir(parents=True)
    original = '{"delivery":"preview","prepare":false}'
    settings.write_text(original)
    with pytest.raises(ValueError):
        backup.restore(snapshot, target)
    assert settings.read_text() == original


@pytest.mark.parametrize("age,healthy", [(20, True), (1900, False), (-86400, False)])
def test_heartbeat_uses_only_current_board_success(scenario, age, healthy):
    db, _ = scenario
    with db:
        db.execute(
            "UPDATE priority_boards SET last_ok=? WHERE board=?", (NOW - age, S.board)
        )
    assert outage.feeds_current(db, NOW) is healthy
