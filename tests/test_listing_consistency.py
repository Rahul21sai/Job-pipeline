"""Keep personal decisions and employer changes consistent across local consumers."""

from datetime import datetime, timezone
import time

from fastapi import HTTPException
import pytest

from jf import _sweep, regate_stored
from jobfinder import (
    autofill, catalog, config, mail_digest, monitor,
    resume_workspace as studio, store, tracker,
)
from jobfinder.discover import ats_boards
from jobfinder.profile import load_profile
from tests.test_alert_policy import JD, SRC, db, observe, posting, preferences, start  # noqa: F401


def scan(job):
    _sweep(load_profile(), fetch_jds=False, classify=False, verbose=False,
           source_runner=lambda *_: ([job], []))


def preview_count(conn):
    return len(mail_digest._snapshot(conn, datetime.now(timezone.utc), False)[1])


@pytest.mark.parametrize("label", ["Contract", "Contractor", "Temporary", "Fixed-term", "Fixed Term"])
def test_structured_commitment_survives_recheck(start, monkeypatch, label):  # noqa: F811
    row = {"id": "23", "text": "Software Engineer", "descriptionPlain": JD,
           "hostedUrl": "https://jobs.lever.co/example/23",
           "categories": {"location": "Bengaluru", "commitment": label}}
    [job] = ats_boards.lever("example", "Example", get_json=lambda _: [row])
    scan(job)
    for allow, bucket in ((False, "rejected"), (True, "eligible"), (False, "rejected")):
        monkeypatch.setitem(config.ELIGIBILITY, "allow_ftc", allow)
        regate_stored(load_profile())
        with store.session() as conn:
            saved = catalog._lookup(conn, job.fingerprint)
            assert (saved["employment_type"], saved["eligibility"]) == (label, bucket)
            assert preview_count(conn) == int(allow)


def test_stale_profile_cannot_approve_or_stage_or_alert(db, start):  # noqa: F811
    preferences(years_experience_start="2010-01-01")
    observe(start, posting(1, start))
    role = posting(2, start + 60, title="Software Engineer (8+ years of experience)")
    assert monitor.prepare_observation(SRC, observe(start + 60, posting(1, start), role))
    with store.session() as conn:
        [key] = conn.execute("SELECT fingerprint FROM jobs WHERE eligibility='eligible'").fetchone()
        assert preview_count(conn) == 1
        autofill.update_profile(conn, {"first": "Example"})
    draft = studio._prepare(studio.Prepare(job=key, master="Example\n- Built APIs.", jd=JD))
    preferences(years_experience_start=f"{time.gmtime().tm_year - 1}-01-01")
    with store.session() as conn:
        assert preview_count(conn) == 0
        with pytest.raises(autofill.AutofillUnavailable):
            autofill.prepare_packet(conn, key)
    with pytest.raises(HTTPException) as err:
        studio._approve(draft["id"], True)
    assert err.value.status_code == 409


def test_slow_studio_cannot_replay_earlier_employer_data(db, start):  # noqa: F811
    old = posting(1, start)
    observe(start, old)
    earlier = observe(start + 60, old, posting(2, start + 60))
    assert monitor.prepare_observation(SRC, earlier)
    observe(start + 120, old, posting(2, start + 60, title="QA Engineer"))
    assert monitor.prepare_observation(SRC, earlier)
    with store.session() as conn:
        [record] = conn.execute("SELECT title,eligibility FROM jobs")
        assert tuple(record) == ("QA Engineer", "rejected")
        assert preview_count(conn) == 0


def test_already_applied_is_not_a_new_match(db, start):  # noqa: F811
    old = posting(1, start)
    observe(start, old)
    assert monitor.prepare_observation(SRC, observe(start + 60, old, posting(2, start + 60)))
    with tracker.session(write=True) as conn:
        assert preview_count(conn) == 1
        [job] = conn.execute("SELECT id FROM jobs").fetchone()
        app = tracker.add_discovered(conn, job)
        tracker.record_sent(conn, app, at=store.now(), channel="careers_page", source="none")
        assert preview_count(conn) == 0


def test_broad_scan_respects_original_employer_deadline(start):  # noqa: F811
    row = {**posting(2, start), "application_deadline": "2020-01-12T13:00:00+05:30"}
    [role] = ats_boards.greenhouse("example", "Example", get_json=lambda _: {"jobs": [row]})
    assert role.source_expires_at == int(datetime(2020, 1, 12, 7, 30, tzinfo=timezone.utc).timestamp())
    scan(role)
    with store.session() as conn:
        assert not store.list_jobs(conn)
        assert preview_count(conn) == 0


def test_recheck_confirms_relisted_job_without_renewing_digest(db, start):  # noqa: F811
    old, role = posting(1, start), posting(2, start + 60)
    observe(start, old)
    assert monitor.prepare_observation(SRC, observe(start + 60, old, role))
    for delay in (120, 180):
        assert not observe(start + delay, old).failed
    checks = []
    for delay in (240, 300):
        assert not observe(start + delay, old, role).failed
        with store.session() as conn:
            [job] = conn.execute("SELECT last_seen, assessed_at FROM jobs")
            checks.append(tuple(job))
    assert checks[0][0] < checks[1][0]
    assert checks[0][1] == checks[1][1]
