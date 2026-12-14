"""Read-only proposal and monitor evidence tests, with no real employer calls."""

from contextlib import closing
import json
import time

import pytest

from jobfinder import catalog, config, job_insights, monitor, monitor_state, outreach
from jobfinder import resume_workspace as studio
from jobfinder import store, watch, work_inbox
from jobfinder.discover.base import JobPosting

SOURCE = monitor.Source("greenhouse:example", "Example Co", 60)
URL = "https://job-boards.greenhouse.io/example/jobs/456"
JD = "Build Python services. Minimum 1 year of experience."
BULLET = "Built Python services for inventory tracking."


@pytest.fixture
def role(monkeypatch, tmp_path):
    monkeypatch.delenv("JF_HOSTED", raising=False)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.db")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    job = JobPosting(SOURCE.board, SOURCE.company, "Backend Engineer", "Bengaluru",
                     URL, JD, req_id="ENG-412", board_posting_id="456")
    with store.session() as conn:
        store.upsert_job(conn, job)
    return job


def read(role):
    with store.session() as conn:
        conn.execute("PRAGMA query_only = ON")
        return job_insights.insights(conn, catalog._lookup(conn, role.fingerprint))


def version(role, approved=True, parent=None):
    master = ("Sample Applicant\napplicant@example.test\n- Python contact: private@example.test\n"
              f"- {BULLET}\n- Updated documentation.")
    if parent:
        master += "\n- Developed additional Python APIs."
    prepared = studio._prepare(studio.Prepare(job=role.fingerprint, jd=JD, master=master, base_id=parent))
    if approved:
        studio._approve(prepared["id"], True)
    return prepared["id"]


def test_proposal_uses_one_approved_example_and_exact_vacancy(role):
    with store.session() as conn:
        work_inbox._prepare(conn)
        for name, company, title, stage in [
            ("Maya", "Example Co", "Backend Engineer", "Saved"),
            ("Aman", "Example Co", "Accountant", "Saved"),
            ("Abel", "Example LLC", "Backend Engineer", "Saved"),
            ("Anu", "Example Co", "Backend Engineer", "Closed"),
            ("a@example.test", "Example Co", "Backend Engineer", "Saved"),
        ]:
            conn.execute("""INSERT INTO relationship_contacts(name,company,title,profile,stage,due,updated,version)
                          VALUES(?,?,?,'PRIVATE_LINK',?,'','',1)""", (name, company, title, stage))
        outreach.record(conn, catalog_key=role.fingerprint, channel="Referral request")
    result = read(role)
    assert not watch.STATE.exists()
    assert result["availability"]["state"] == "unknown"
    proposal = result["referral"]
    assert proposal["url"] == URL
    assert proposal["requisition"] == "ENG-412"
    assert proposal["posting_id"] == "456"
    assert proposal["prior"] == "Referral request · Drafted"
    assert proposal["contact"] == "Maya"
    assert "related title" in proposal["contact_reason"]
    assert not proposal["achievement"]
    first = version(role)
    result = read(role)
    assert result["referral"]["achievement"] == BULLET
    assert not any(value in json.dumps(result) for value in (
        "PRIVATE_LINK", "example.test", role.fingerprint, "Aman", "Abel", "Anu"))
    version(role, approved=False, parent=first)
    assert not read(role)["referral"]["achievement"]
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM outreach_log").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0


def test_native_id_optional_and_public_id_stays_distinct(role):
    with store.session() as conn:
        conn.execute("UPDATE jobs SET req_id=NULL, url=?", (URL + "?utm_source=test",))
    proposal = read(role)["referral"]
    assert proposal["url"] == URL
    assert proposal["requisition"] == ""
    assert proposal["posting_id"] == "456"


@pytest.mark.parametrize("url", [
    "https://job-boards.greenhouse.io/another/jobs/456",
    URL.replace("456", "457"), URL + "?token=private", URL + "#job/789",
    "https://unrelated.example/jobs/456",
])
def test_invalid_or_unresolved_links_are_not_suggested(role, url):
    with store.session() as conn:
        conn.execute("UPDATE jobs SET url=?", (url,))
    proposal = read(role)["referral"]
    assert not proposal["url"] and not proposal["requisition"]


def test_imported_opening_needs_a_verified_review(role):
    from jobfinder import private_pack
    with store.session() as conn:
        private_pack.opening_rows(conn, [(1, {
            "company": "Second Co", "title": role.title, "source_seen_at": store.now(),
            "official_url": URL.replace("example", "second"), "posting_id": "456",
        })])
        item = next(job for job in catalog._rows(conn) if job["source"] == "private_pack")
        assert not job_insights.insights(conn, item)["referral"]["url"]


def test_applied_or_expired_disables_referral(role):
    with store.session() as conn:
        conn.execute("UPDATE jobs SET status='applied'")
    assert not read(role)["referral"]["url"]
    with store.session() as conn:
        conn.execute("UPDATE jobs SET status='new', source_expires_at=1")
    assert read(role)["availability"]["state"] == "expired"
    assert not read(role)["referral"]["url"]


@pytest.fixture
def snapshots(role, monkeypatch):
    start = int(time.time()) - 500
    monkeypatch.setattr(job_insights, "time", type("Clock", (), {"time": lambda: start + 500}))
    with closing(monitor_state.connect()) as db:
        monitor_state.start(db, monitor.Settings((SOURCE,), "preview", False), start)

    def observe(offset, *, absent=False, error=False, text=JD):
        def fake(source, raw):
            if error:
                raise watch.WatchError("snapshot error")
            jobs = [] if absent else [dict(
                id=456, title=role.title, absolute_url=URL, location={"name": role.location},
                content=text,
            )]
            return watch.snapshot(source.board, get=lambda _: {"jobs": jobs}, capture=raw)

        return monitor.poll(SOURCE, False, fetch=fake, clock=lambda: start + offset)

    return start, observe


def test_monitor_checks_preserve_success_on_error(role, snapshots):
    start, observe = snapshots
    observe(0)
    assert read(role)["availability"]["state"] == "stale"
    observe(400)
    before = read(role)["availability"]
    assert before["state"] == "seen"
    assert before["source"] == SOURCE.board
    assert before["checked_at"] == watch._stamp(start + 400)
    assert observe(460, error=True).failed
    after = read(role)["availability"]
    assert after["state"] == "unknown"
    assert after["checked_at"] == before["checked_at"]


def test_removal_needs_two_complete_misses(role, snapshots):
    start, observe = snapshots
    observe(0)
    observe(425, absent=True)
    assert read(role)["availability"]["state"] == "unknown"
    observe(485, absent=True)
    result = read(role)
    assert result["availability"]["state"] == "unlisted"
    assert result["availability"]["event_at"] == watch._stamp(start + 485)
    assert not result["referral"]["url"]


def test_monitor_edit_blocks_prior_example_even_if_catalog_not_refreshed(role, snapshots):
    start, observe = snapshots
    observe(0)
    version(role)
    with store.session() as conn:
        conn.execute("UPDATE resume_versions SET created_at=?", (watch._stamp(start + 50),))
    observe(480, text="New requirement for Java")
    result = read(role)
    assert result["availability"]["state"] == "changed"
    assert result["availability"]["review_required"]
    assert result["availability"]["event_at"] == watch._stamp(start + 480)
    assert not result["referral"]["achievement"]


def test_revised_catalog_invalidates_evidence_without_monitor(role):
    version(role)
    with store.session() as conn:
        conn.execute("UPDATE jobs SET description='Java platform'")
    result = read(role)
    assert result["availability"]["state"] == "changed"
    assert not result["referral"]["achievement"]


def test_snapshot_never_uses_a_different_posting_or_hosted_local_files(role, snapshots, monkeypatch):
    _, observe = snapshots
    observe(450)
    with closing(monitor_state.connect()) as db, db:
        db.execute("UPDATE priority_posts SET ident='id:789'")
    assert not read(role)["availability"]["checked_at"]
    with store.session() as conn:
        job = catalog._lookup(conn, role.fingerprint)
        monkeypatch.setattr(config, "hosted", lambda: True)
        assert job_insights._snapshot(job, "456") is None


def test_a_relisting_clears_a_removal_but_keeps_change_visible(role, snapshots):
    start, observe = snapshots
    observe(0)
    observe(90, absent=True)
    observe(180, absent=True)
    with store.session() as conn:
        conn.execute("UPDATE jobs SET last_seen=?", (watch._stamp(start),))
    observe(460)
    result = read(role)
    assert result["availability"]["state"] == "changed"
    assert result["availability"]["event_at"] == watch._stamp(start + 460)


def test_ambiguous_vacancy_never_suggests_an_example(role):
    version(role)
    with store.session() as conn:
        job = catalog._lookup(conn, role.fingerprint)
        job["identity_review"] = "Two posting IDs conflict."
        result = job_insights.insights(conn, job)
    assert not result["referral"]["url"] and not result["referral"]["achievement"]


def test_corrupt_capture_blocks_quote_and_unreadable_monitor_is_unknown(role):
    version(role)
    watch.STATE.write_bytes(b"monitor not readable")
    assert read(role)["availability"]["state"] == "unknown"
    with store.session() as conn:
        conn.execute("UPDATE resume_versions SET source_json='{'")
    result = read(role)
    assert result["availability"]["review_required"] and not result["referral"]["achievement"]


@pytest.mark.parametrize("bullet", [
    "My private access token for Python",
    "Built a Python API at github.com/private-account",
    "Python references on linkedin.com/in/my-profile",
])
def test_personal_or_sensitive_bullets_are_never_suggested(role, bullet):
    version(role)
    with store.session() as conn:
        conn.execute("UPDATE resume_versions SET draft=?", ("- " + bullet,))
    assert not read(role)["referral"]["achievement"]


@pytest.mark.parametrize("source,url,req", [
    ("workday:example", "https://example.wd5.myworkdayjobs.com/Careers/job/Pune/Engineer_ENG-412", "ENG-412"),
    ("amazon", "https://www.amazon.jobs/en/jobs/12345/software-engineer", "12345"),
    ("oracle:jpmc", "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/1234", "1234"),
    ("goldman:external", "https://higher.gs.com/roles/98765", "98765"),
])
def test_supported_enterprise_postings_require_an_exact_id(role, source, url, req):
    other = JobPosting(source, "Enterprise", role.title, "Pune", url, JD, req_id=req)
    with store.session() as conn:
        store.upsert_job(conn, other)
    referral = read(other)["referral"]
    assert referral["url"] == url and referral["requisition"] == req
    with store.session() as conn:
        conn.execute("UPDATE jobs SET req_id='REPLACED' WHERE fingerprint=?", (other.fingerprint,))
    assert not read(other)["referral"]["url"]


def test_invalid_monitor_metadata_is_not_proof_of_availability(role, snapshots):
    _, observe = snapshots
    observe(480)
    with closing(monitor_state.connect()) as db, db:
        db.execute("UPDATE priority_posts SET deadline='invalid'")
    assert read(role)["availability"]["state"] == "unknown"
