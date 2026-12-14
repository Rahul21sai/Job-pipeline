"""Compare active-list decisions in additional local views after a complete withdrawal."""
from importlib.util import find_spec

from fastapi.testclient import TestClient
import pytest

from jobfinder import advisor_review, catalog, monitor, store
from jobfinder.web import app
from tests.test_alert_policy import SRC, db, observe, posting, start  # noqa: F401

OPTIONS = dict(q="", role_family="", experience="", work_mode="", location="", limit=20, offset=0)


def setup_listing(start):  # noqa: F811
    observe(start, posting(1, start))
    live = {**posting(2, start + 60), "requisition_id": "ENG-1029"}
    assert monitor.prepare_observation(SRC, observe(start + 60, posting(1, start), live))
    [job] = catalog.catalog_jobs(view="for_you", **OPTIONS)["jobs"]
    with store.session() as conn:
        [job_id] = conn.execute("SELECT id FROM jobs").fetchone()
    return job["id"], job_id


def test_legacy_brief_and_advisor_after_delisting(db, start):  # noqa: F811
    _, job_id = setup_listing(start)
    for at in (120, 180):
        assert not observe(start + at, posting(1, start)).failed
    catalog_status = catalog.catalog_jobs(view="all", **OPTIONS)["jobs"][0]["status"]
    with store.session() as conn:
        try:
            advisor_review.require_current_job(store.get_job(conn, job_id), job_id)
            may_tailor = True
        except ValueError:
            may_tailor = False
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 41000)) as client:
        saved = client.get("/api/advisor/jobs").json()
        decision = client.get(f"/api/advisor/jobs/{job_id}").json()["evaluation"]["decision"]
        brief = client.get("/api/brief").json()["summary"]["apply"]
    observed = (catalog_status, len(saved), decision, brief, may_tailor)
    print("Catalog, advisor list size, advisor detail, apply count in brief, tailoring check:", observed)
    assert observed == ("delisted", 0, "skip", 0, False)


@pytest.mark.skipif(not find_spec("jobfinder.job_insights"), reason="Needs PR 9")
def test_pr9_referral_requisition(db, start):  # noqa: F811
    key, _ = setup_listing(start)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 41000)) as client:
        panel = client.get(f"/api/catalog/jobs/{key}/review").json()["referral"]
    observed = (catalog.catalog_jobs(view="all", **OPTIONS)["jobs"][0]["requisition_id"],
                panel["posting_id"], panel["requisition"])
    print("Catalog requisition, referral posting ID, referral requisition:", observed)
    assert observed == ("ENG-1029", "2", "ENG-1029")
