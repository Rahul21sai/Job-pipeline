"""Application receipts should survive new sources and campaign links without double counting."""

import pytest

from jobfinder import catalog, config, store, tracker, workflow_agent
from jobfinder.discover.base import JobPosting
from tests.test_v1_journey import journey, track_manually  # noqa: F401
from tests.test_vacancy_identity import ASHBY, JOB, YC, import_snapshot

SUBMIT = {"at": "2026-01-01T00:00:00Z", "channel": "careers_page", "source": "none"}


@pytest.mark.parametrize("suffix", ["?gh_src=fixture", "?utm_source=digest"])
def test_manual_submission_before_capture_stops_drafts_and_alerts(journey, suffix):  # noqa: F811
    client, poll, role, messages = journey
    prior = track_manually(client, role, suffix)
    assert poll(60, role) is None and poll(120, role) is None and not messages
    [job] = client.get("/api/catalog/jobs?view=all").json()["jobs"]
    assert job["status"] == "applied" and not client.get("/api/catalog/jobs").json()["total"]
    agent = client.get("/api/agent/state", params={"job": job["id"]}).json()
    assert agent["vacancy"]["applied"] and agent["vacancy"]["tracker_id"] == prior
    assert agent["vacancy"]["resume_versions"] == 0 and agent["next"]["id"] == "follow_up"
    assert "already" in workflow_agent._draft(job["id"]).lower()


@pytest.fixture()
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "tracker.db")


def test_linked_submission_prevents_manual_repeat_but_allows_another_role(ledger):
    with tracker.session(write=True) as db:
        ident = store.upsert_job(db, JOB)[0]
        applied = tracker.add_discovered(db, ident)
        tracker.record_sent(db, applied, **SUBMIT)
        for link in (ASHBY, ASHBY + "/application?utm_medium=digest"):
            assert tracker.add_external(db, JOB.company, JOB.title, link) == applied
        distinct = tracker.add_external(db, JOB.company, JOB.title, ASHBY + "?job=999")
        assert distinct != applied
        tracker.record_sent(db, distinct, **SUBMIT)
        assert tracker.dashboard(db)["counts"]["sent"] == 2


def test_corroborated_publisher_alias_reuses_the_receipt(ledger, tmp_path):
    import_snapshot(tmp_path)
    with tracker.session(write=True) as db:
        ident = store.upsert_job(db, JOB)[0]
        applied = tracker.add_discovered(db, ident)
        tracker.record_sent(db, applied, **SUBMIT)
        again = tracker.add_external(db, JOB.company, JOB.title, YC + "?utm_medium=digest")
        assert again == applied


def test_legacy_manual_receipt_beats_linked_unsent_draft(ledger):
    with tracker.session(write=True) as db:
        submitted = tracker.add_external(db, JOB.company, JOB.title, ASHBY + "?utm_source=feed")
        tracker.record_sent(db, submitted, **SUBMIT)
        job_id = store.upsert_job(db, JOB)[0]
        draft = store.record_application(db, job_id=job_id, company=JOB.company, role=JOB.title)
        with pytest.raises(ValueError, match="already recorded"):
            tracker.record_sent(db, draft, **SUBMIT)
        row = catalog._lookup(db, JOB.fingerprint)
        assert workflow_agent._tracking(db, row)["id"] == submitted
        assert tracker.add_discovered(db, job_id) == submitted


def test_tracker_does_not_collapse_job_ids_sharing_a_board_page(ledger):
    with tracker.session(write=True) as db:
        ids = [store.upsert_job(db, JobPosting(
            "greenhouse:example", "Example", "Software Engineer", board_posting_id=ident,
            url="https://careers.example.org/shared",
        ))[0] for ident in ("123", "124")]
        for ident in ids:
            tracker.record_sent(db, tracker.add_discovered(db, ident), **SUBMIT)
        assert tracker.dashboard(db)["counts"]["sent"] == 2


def test_legacy_role_snapshot_migrates_without_replacing_text(ledger):
    with store.session() as db:
        app_id = store.record_application(db, company="Example", role="Backend Engineer")
        db.execute("CREATE TABLE tracker_role_snapshots(app INTEGER PRIMARY KEY, description TEXT NOT NULL)")
        db.execute("INSERT INTO tracker_role_snapshots VALUES(?, 'Original role')", (app_id,))
    for _ in range(2):
        with tracker.session() as db:
            tracker.row(db, app_id)
            assert tuple(db.execute("SELECT description,location,source FROM tracker_role_snapshots").fetchone()) == (
                "Original role", None, None,
            )


def test_lever_application_form_and_listing_share_one_receipt(ledger):
    posting = "https://jobs.lever.co/example/9f5adc73-fce9-4ea2-839c-862919354c50"
    form = posting + "/apply?lever-source=feed"
    with tracker.session(write=True) as db:
        job = JobPosting("lever:example", "Example", "Developer", url=posting,
                         description="Build Java services", board_posting_id=posting.rsplit("/", 1)[1])
        app_id = tracker.add_discovered(db, store.upsert_job(db, job)[0])
        tracker.record_sent(db, app_id, posting=form, **SUBMIT)
        assert tracker.add_external(db, "Example", "Developer", posting) == app_id
        assert tracker.row(db, app_id)["job_url"] == form
        assert db.execute("SELECT description FROM tracker_role_snapshots").fetchone()[0] == job.description


def test_manual_publisher_receipt_blocks_alert_for_verified_direct_link(ledger, tmp_path):
    from jobfinder import monitor_state

    import_snapshot(tmp_path)
    with tracker.session(write=True) as db:
        app = tracker.add_external(db, JOB.company, JOB.title, YC)
        tracker.record_sent(db, app, **SUBMIT)
        store.upsert_job(db, JOB)
        assert JOB.fingerprint in catalog._submitted(db)
    candidate = {"company": JOB.company, "url": ASHBY, "board": JOB.source, "ident": "id:" + JOB.board_posting_id}
    assert JOB.fingerprint in monitor_state._already_applied([candidate])
