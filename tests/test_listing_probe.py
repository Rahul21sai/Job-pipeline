"""Synthetic employer changes from the December pilot."""
from datetime import datetime, timezone
import time

import pytest
from fastapi import HTTPException

from jobfinder import autofill, catalog, mail_digest, monitor, priority_prepare
from jobfinder import resume_workspace as studio
from jobfinder import store, tracker, watch
from tests.test_alert_policy import SRC, db, deliver, observe, posting, preferences, sent, start  # noqa: F401

OPTIONS = dict(q="", role_family="", experience="", work_mode="", location="", limit=20, offset=0)
MASTER = "Example Engineer\nExperience\n- Built Python services."


def show(view):
    return catalog.catalog_jobs(view=view, **OPTIONS)["jobs"]


def poll(start, at, *jobs):  # noqa: F811
    response = observe(start + at, posting(1, start), *jobs)
    assert not response.failed
    assert response.raw and monitor.prepare_observation(SRC, response)


def approval(version):
    try:
        studio._approve(version["id"], True)
    except HTTPException as exc:
        return exc.status_code
    return 200


def make_draft():
    key = show("all")[0]["id"]
    return studio._prepare(studio.Prepare(job=key, master=MASTER, jd="Python services."))


def routes():
    """Read the digest snapshot and exercise the local autofill packet. No delivery."""
    key = show("all")[0]["id"]
    with store.session() as jobs:
        _, digest = mail_digest._snapshot(jobs, datetime.now(timezone.utc), False)
        autofill.update_profile(jobs, {"first": "Example"})
        try:
            packet = bool(autofill.prepare_packet(jobs, key)["target"])
        except autofill.AutofillUnavailable:
            packet = False
    return {"recommendations": len(show("for_you")), "digest": len(digest), "packet": packet}


CLEAR = {"recommendations": 0, "digest": 0, "packet": False}
ACTIVE = {"recommendations": 1, "digest": 1, "packet": True}


def begin(start):  # noqa: F811
    poll(start, 0)
    poll(start, 60, posting(2, start + 60))
    assert routes() == ACTIVE
    return make_draft()


def test_withdraw_and_restore_unchanged(db, start, sent):  # noqa: F811
    draft = begin(start)
    for at in (120, 180):
        poll(start, at)
    assert approval(draft) == 409 and routes() == CLEAR
    poll(start, 240, posting(2, start + 60))
    assert routes() == ACTIVE and approval(draft) == 200
    assert deliver(db, start + 242) is None and not sent


def test_edited_same_day_location(db, start, sent):  # noqa: F811
    draft = begin(start)
    poll(start, 120, posting(2, start + 60, "Remote, US residents only"))
    assert deliver(db, start + 122) is None and not sent
    assert (routes(), approval(draft)) == (CLEAR, 409)


@pytest.mark.parametrize("delay,first_sent", [(240, False), (240, True), (2 * watch.DAY, True)])
def test_changed_relist(db, start, sent, delay, first_sent):  # noqa: F811
    draft = begin(start)
    if first_sent:
        assert deliver(db, start + 62) == "accepted"
    for at in (120, 180):
        poll(start, at)
    withdrawn = routes()
    moved = posting(2, start + delay, "Remote, US residents only")
    poll(start, delay, moved)
    poll(start, delay + 60, moved)
    assert deliver(db, start + delay + 62) is None and len(sent) == int(first_sent)
    [job] = show("all")
    observed = (withdrawn, job["location"], routes(), approval(draft))
    print("Before relist, after relist location, routes, approval:", observed)
    assert observed == (CLEAR, "Remote, US residents only", CLEAR, 409)


def test_edit_to_qa(db, start, sent):  # noqa: F811
    draft = begin(start)
    poll(start, 120, posting(2, start + 60, title="QA Engineer"))
    assert deliver(db, start + 122) is None and not sent
    observed = (show("all")[0]["title"], routes(), approval(draft))
    print("Title, routes, approval:", observed)
    assert observed == ("QA Engineer", CLEAR, 409)


def test_title_min_versus_draft(db, start, sent):  # noqa: F811
    preferences(years_experience_start=f"{time.gmtime().tm_year - 1}-01-01")
    priority_prepare.MASTER.write_text(MASTER)
    poll(start, 0)
    poll(start, 60, posting(2, start + 60, title="Software Engineer (8+ years of experience)",
                            jd="Develop Python services. Minimum 1 year of experience with Python."))
    deliver(db, start + 62)
    with store.session() as jobs:
        bucket = jobs.execute("SELECT eligibility FROM jobs").fetchone()[0]
    captured = db.execute("SELECT outcome, version_id FROM priority_captures").fetchone()
    observed = (len(sent), bucket, routes(), *captured)
    print("Mock notifications, stored verdict, routes, outcome, version ID:", observed)
    assert observed == (0, "rejected", CLEAR, "Check eligibility and employer details", None)


def test_requisition_edit(db, start, sent):  # noqa: F811
    poll(start, 0)
    poll(start, 60, {**posting(2, start + 60), "requisition_id": "R001"})
    first = show("all")[0].get("requisition_id")
    poll(start, 120, {**posting(2, start + 60), "requisition_id": "R222"})
    assert (first, show("all")[0].get("requisition_id")) == ("R001", "R222")


def test_updated_deadline_before_today(db, start, sent):  # noqa: F811
    draft = begin(start)
    closed = {**posting(2, start + 60), "application_deadline": watch._stamp(start + 110)}
    poll(start, 120, closed)
    poll(start, 180, closed)
    assert deliver(db, start + 182) is None and not sent
    observed = (show("all")[0]["status"], routes(), approval(draft))
    print("Status, routes, approval:", observed)
    assert observed == ("expired", CLEAR, 409)


def test_applied_record_survives_removal_and_return(db, start, sent):  # noqa: F811
    begin(start)
    with tracker.session(write=True) as jobs:
        [job_id] = jobs.execute("SELECT id FROM jobs").fetchone()
        app = tracker.add_discovered(jobs, job_id)
        tracker.record_sent(jobs, app, at=store.now(), channel="careers_page",
                            source="none", receipt="EXAMPLE-22")
    for at in (120, 180):
        poll(start, at)
    poll(start, 240, posting(2, start + 60))
    with tracker.session(write=True) as jobs:
        assert tracker.add_discovered(jobs, job_id) == app
        row = tracker.row(jobs, app)
        assert row["receipt"] == "EXAMPLE-22" and row["outcome"] == "applied"
        with pytest.raises(ValueError, match="already marked"):
            tracker.record_sent(jobs, app, at=store.now(), channel="careers_page", source="none")
    assert show("all")[0]["status"] == "applied" and not show("for_you")
