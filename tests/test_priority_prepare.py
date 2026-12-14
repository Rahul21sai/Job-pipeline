"""Exercise the watcher with the actual catalog, gates and studio. No external calls."""
import sqlite3

import pytest

from jobfinder import config, llm, priority_prepare, store, watch

T = 1797000000
MASTER = "Example Engineer\nExperience\n- Built Python services.\n- Maintained Redis clusters."
JD = "Develop Python services. Minimum 0 years of experience."
BOARD = "greenhouse:hackerrank"


def posting(i, *, title="Software Engineer I", location="Bengaluru, India", jd=JD, age=100):
    return {"id": i, "absolute_url": f"https://boards.greenhouse.io/hackerrank/jobs/{i}",
            "title": title, "location": {"name": location}, "content": jd,
            "first_published": watch._stamp(T + 900 - age) if age is not None else None}


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    path = tmp_path / "priority.db"
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(priority_prepare, "MASTER", tmp_path / "master.txt")
    priority_prepare.MASTER.write_text(MASTER, encoding="utf-8")
    monkeypatch.setattr(llm, "call_llm", lambda *_a, **_kw: pytest.fail("unexpected model request"))
    monkeypatch.setattr(watch.notify, "configured", lambda _: True)
    received = []
    monkeypatch.setattr(watch.notify, "send", lambda text, *_: received.append(text) or True)
    fetches = []
    original = watch.snapshot

    def poll(when, jobs, *args, board=BOARD, reject=False):
        def snapshot(key, *, capture=None):
            def get(url):
                fetches.append(url)
                if reject:
                    raise watch.Limited("1800")
                return jobs if isinstance(jobs, dict) or board.startswith("lever:") else {"jobs": jobs}
            return original(key, get=get, capture=capture)
        monkeypatch.setattr(watch, "snapshot", snapshot)
        monkeypatch.setattr(watch.time, "time", lambda: when)
        return watch.main(["--board", board, "--db", str(path), "--interval-minutes", "15",
                           "--prefer-india", "--prepare", *args])

    return poll, received, fetches, path


def test_one_response_alert_then_local_unapproved_draft(pilot, monkeypatch):
    poll, messages, queries, path = pilot
    assert poll(T, [posting(1)], "--send") == 0
    assert not messages and not config.DB_PATH.exists()

    def send(text, *_):
        assert not config.DB_PATH.exists()
        messages.append(text)
        return True

    monkeypatch.setattr(watch.notify, "send", send)
    for offset in (900, 1000, 1800):
        assert poll(T + offset, [posting(1), posting(2)], "--send") == 0
    assert len(queries) == 3 and all(x.endswith("?content=true") for x in queries)
    assert len(messages) == 1 and "/jobs/2" in messages[0]
    with store.session() as db:
        [job] = db.execute("SELECT * FROM jobs").fetchall()
        [version] = db.execute("SELECT * FROM resume_versions").fetchall()
        assert job["eligibility"] == "eligible" and version["job_key"] == job["fingerprint"]
        assert not version["approved_at"] and version["draft"] == MASTER.split("\n- Maintained")[0]
        assert db.execute("SELECT count(*) FROM applications").fetchone()[0] == 0
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM priority_captures").fetchone()[0] == 1


def test_no_draft_for_unclear_or_unavailable_and_no_baseline_spam(pilot):
    poll, messages, _, _path = pilot
    poll(T, [])
    assert poll(T + 900, [posting(1, jd=""), posting(2, location="Remote - US"),
                          posting(3, title="QA Engineer"), posting(4, age=None)]) == 0
    assert not messages
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM resume_versions").fetchone()[0] == 0


@pytest.mark.parametrize("board", ["lever:demo", "ashby:demo"])
def test_lever_and_ashby_first_appearance(pilot, monkeypatch, board):
    poll, messages, _, _path = pilot
    monkeypatch.setattr(watch, "boards", lambda: {board: "Example"})
    if board.startswith("lever:"):
        jobs = [{"id": "1", "text": "Software Engineer I", "categories": {"location": "Bengaluru"},
                 "hostedUrl": "https://jobs.lever.co/demo/1", "descriptionPlain": JD}]
    else:
        jobs = [{"id": "2", "title": "Software Engineer I", "location": "Bengaluru",
                 "jobUrl": "https://jobs.ashbyhq.com/demo/2", "descriptionPlain": JD}]
    poll(T, [], board=board)
    assert poll(T + 900, jobs, "--include-undated", "--send", board=board) == 0
    assert len(messages) == 1 and "first appearance" in messages[0]
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM resume_versions").fetchone()[0] == 1


def test_unknown_delivery_does_not_cancel_preparation_or_retry(pilot, monkeypatch):
    poll, messages, _, _path = pilot
    poll(T, [])
    monkeypatch.setattr(watch.notify, "send", lambda text, *_: messages.append(text) and True)
    assert poll(T + 900, [posting(1)], "--send") == 1
    assert poll(T + 1800, [posting(1)], "--send") == 0
    assert len(messages) == 1
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM resume_versions").fetchone()[0] == 1


def test_late_arrival_preference_and_missing_master(pilot):
    poll, messages, _, _path = pilot
    priority_prepare.MASTER.unlink()
    # This applicant accepts US work too, so only the order and the cap decide.
    preferences = config.ROOT / "private" / "search-profile.json"
    preferences.parent.mkdir()
    preferences.write_text('{"locations": ["Bengaluru", "United States", "Remote"]}')
    poll(T, [])
    rows = [posting(i, location="Remote - United States") for i in range(6)]
    rows.extend([posting(99, age=1200), posting(98, age=90000)])
    assert poll(T + 900, rows, "--send", "--include-delayed") == 0
    assert len(messages) == 5 and "/jobs/99" in messages[0]
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 5
        assert db.execute("SELECT count(*) FROM resume_versions").fetchone()[0] == 0


def test_incomplete_snapshot_no_capture_and_recovery(pilot):
    poll, messages, _, _path = pilot
    poll(T, [])
    assert poll(T + 900, {"jobs": [posting(1)], "meta": {"total": 2}}, "--send") == 1
    assert not messages and not config.DB_PATH.exists()
    assert poll(T + 1800, [posting(1)], "--send") == 0 and len(messages) == 1


def test_correction_updates_saved_description_without_duplicating(pilot):
    poll, messages, _, path = pilot
    poll(T, [])
    assert poll(T + 900, [posting(1)], "--send") == 0
    updated = JD.replace("Python", "Java")
    assert poll(T + 1800, [posting(1, jd=updated)], "--send") == 0
    assert len(messages) == 1
    with store.session() as db:
        assert db.execute("SELECT description FROM jobs").fetchone()[0] == updated
        assert db.execute("SELECT count(*) FROM resume_versions").fetchone()[0] == 1
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_id FROM priority_captures").fetchone()[0] == 1


def test_retry_clock_and_corrected_publication(pilot, monkeypatch):
    poll, messages, _, _path = pilot
    pauses = []

    def stop(delay):
        pauses.append(delay)
        raise KeyboardInterrupt

    monkeypatch.setattr(watch.time, "sleep", stop)
    poll(T, [], "--loop")
    assert pauses == [901]
    poll(T + 900, [posting(1, age=None)], "--send")
    assert not messages
    poll(T + 1800, [posting(1)], "--send")
    assert len(messages) == 1
    assert poll(T + 2700, [], "--loop", reject=True) == 1
    assert pauses[-1] == 1801


def test_bad_modes_are_rejected(tmp_path, monkeypatch):
    args = ["--board", BOARD, "--db", str(tmp_path / "demo.db"), "--prepare"]
    with pytest.raises(SystemExit):
        watch.main(args + ["--dry-run"])
    monkeypatch.setenv("JF_HOSTED", "1")
    with pytest.raises(SystemExit):
        watch.main(args)


@pytest.mark.parametrize("age", [100_000, -1_000])
def test_date_correction_never_promotes_old_or_future_jobs(pilot, age):
    poll, messages, _, path = pilot
    poll(T, [])
    poll(T + 900, [posting(1, age=None)], "--send")
    assert poll(T + 1800, [posting(1, age=age)], "--send",
                "--include-undated", "--include-delayed") == 0
    assert not messages and not config.DB_PATH.exists()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT state FROM priority_posts").fetchone()[0] == "backfill"


def test_only_recent_live_title_corrections_create_one_alert_and_draft(pilot):
    poll, messages, _, path = pilot
    baseline = posting(1, title="QA Engineer")
    poll(T, [baseline])
    poll(T + 900, [baseline, posting(2, title="QA Engineer"),
                   posting(3, title="QA Engineer"), posting(4, title="QA Engineer", age=100_000)],
         "--send")
    poll(T + 1800, [baseline, posting(2, title="QA Engineer")], "--send")
    assert not messages
    corrected = [posting(i) for i in (1, 2, 3, 4)]
    assert poll(T + 2700, corrected, "--send") == 0
    assert len(messages) == 1 and "/jobs/2" in messages[0]
    assert poll(T + 3600, [posting(2, title="Software Engineer II")], "--send") == 0
    assert len(messages) == 1
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM resume_versions").fetchone()[0] == 1
    with sqlite3.connect(path) as db:
        assert dict(db.execute("SELECT ident,state FROM priority_posts")) == {
            "id:1": "baseline", "id:2": "sent", "id:3": "held", "id:4": "backfill"}


def test_queued_publication_change_requires_valid_time_but_unchanged_backlog_survives(pilot):
    poll, messages, _, _ = pilot
    poll(T, [])
    poll(T + 900, [posting(i) for i in (1, 2, 3)])
    assert poll(T + 1800, [posting(1, age=100_000), posting(2, age=-1_000), posting(3)],
                "--send", "--include-undated") == 0
    assert len(messages) == 1 and "/jobs/3" in messages[0]
