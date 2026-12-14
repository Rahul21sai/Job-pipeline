"""One application per approved PDF, with a durable checkpoint before Submit."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobfinder import (application_email, autofill, autofill_screen, catalog, config, portal,
                       resume_workspace as studio, store, tracker, tracker_web, watch)
from jobfinder.discover.base import JobPosting
from jobfinder.profile import Profile
from tests.test_home_dashboard import chromium as chromium

ORIGIN = {"Origin": "http://localhost", "X-RoleTrail": "local"}
UUID = "8f4b0d58-e0e5-44e5-adc8-68f859f77899"
CONTACT = {"full": "Anya Example", "email": "anya@example.test"}
MASTER = "Anya Example\nanya@example.test\n- Delivered Python APIs."


@pytest.fixture()
def owner(tmp_path, monkeypatch):
    monkeypatch.delenv("JF_HOSTED", raising=False)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "local.db")
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.db")
    monkeypatch.setattr(config, "ELIGIBILITY", {})
    profile = Profile(target_titles=["Software Engineer"], locations=["Bengaluru"],
                      skills=["Python"], years_experience_start="2019-01-01")
    monkeypatch.setattr(catalog, "load_profile", lambda: profile)
    app = FastAPI()
    for router in (autofill.router, autofill_screen.router, tracker_web.router, portal.router):
        app.include_router(router)
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 45000))

    def seed(approve=True, lever=True):
        description = "Build Python APIs. Minimum 1 year of experience. Send your résumé to careers@example.test."
        source, url, ident = (("lever:example", "https://jobs.lever.co/example/" + UUID, UUID)
                              if lever else ("greenhouse:example", "https://boards.greenhouse.io/example/jobs/21", "21"))
        posting = JobPosting(source, "Example Inc", "Software Engineer", "Bengaluru", url,
                             description=description, board_posting_id=ident)
        with store.session() as conn:
            job_id, _ = store.upsert_job(conn, posting)
            store.set_eligibility(conn, job_id, "eligible", [])
            autofill.update_profile(conn, CONTACT)
        version = studio._prepare(studio.Prepare(job=posting.fingerprint, master=MASTER, jd=description))
        if approve:
            studio._approve(version["id"], True)
        return posting.fingerprint

    def post(action, **payload):
        return client.post("/api/autofill/portal-" + action, json=payload, headers=ORIGIN)

    def prepare(key):
        response = post("prepare", job=key)
        assert response.status_code == 200, response.text
        packet = response.json()
        return dict(packet["portal"], job=key, target=packet["target"], expires_at=packet["expires_at"],
                    form_sha256="f" * 64)

    return SimpleNamespace(client=client, post=post, seed=seed, prepare=prepare, profile=profile)


def test_contact_packet_never_enables_submission(owner):
    job = owner.seed(approve=False)
    packet = owner.client.post("/api/autofill/packet", headers=ORIGIN, json={"job": job})
    assert packet.is_success and "portal" not in packet.json()
    assert owner.post("prepare", job=job).status_code == 409
    for headers in ({}, {**ORIGIN, "Origin": "https://jobs.lever.co"}):
        assert owner.client.post("/api/autofill/portal-prepare", headers=headers, json={"job": job}).status_code == 403
    assert owner.post("prepare", job=owner.seed(lever=False)).status_code == 409


@pytest.mark.parametrize("change", ["contact", "profile", "age", "expired", "url", "pdf", "version", "revoked"])
def test_recheck_before_submit(owner, change):
    job = owner.seed()
    data = owner.prepare(job)
    with store.session() as conn:
        if change == "contact":
            autofill.update_profile(conn, {"full": "Anya Changed"})
        if change == "profile":
            owner.profile.target_titles = ["Accountant"]
        if change == "age":
            conn.execute("UPDATE jobs SET last_seen='2023-01-01T12:00:00+00:00'")
        if change == "expired":
            conn.execute("UPDATE portal_attempts SET expires=1")
            data["expires_at"] = 1
    if change == "url":
        data["target"] += "?other"
    if change == "pdf":
        data["pdf_sha256"] = "1" * 64
    if change == "version":
        data["version_id"] += 1
    if change == "revoked":
        state = owner.post("status", job=job).json()
        assert owner.post("resolve", job=job, checked=True, attempt=state["attempt"],
                          outcome="cancelled").json()["state"] == "cancelled"
    assert owner.post("reserve", **data).status_code == 409


def test_only_once_then_record_exact_receipt_after_restart(owner):
    job = owner.seed()
    data = owner.prepare(job)
    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(lambda _: owner.post("reserve", **data).status_code, range(2)))
    assert sorted(codes) == [200, 409]
    state = owner.post("status", job=job).json()
    assert state["state"] == "pending"
    assert "Check submission in Autofill" in owner.client.get("/tracker").text
    # A stale tab with Cancel preparation visible must never release a reserved attempt.
    assert owner.post("resolve", job=job, checked=True, attempt=state["attempt"],
                      outcome="cancelled").status_code == 409
    assert owner.post("prepare", job=job).status_code == 409
    with tracker.session() as conn:
        assert conn.execute("SELECT applied_at FROM applications").fetchone()[0] is None
        with pytest.raises(portal.HTTPException, match="portal"):
            application_email._packet(conn, catalog._lookup(conn, job), None)
    payload = dict(job=job, attempt=state["attempt"], outcome="confirmed", receipt="TEST-817")
    assert owner.post("resolve", **payload, checked=False).status_code == 409
    result = owner.post("resolve", **payload, checked=True)
    assert result.status_code == 200, result.text
    assert owner.post("status", job=job).json()["state"] == "confirmed"
    assert "Check submission in Autofill" not in owner.client.get("/tracker").text
    assert owner.post("resolve", **payload, checked=True).status_code == 409
    assert owner.post("prepare", job=job).status_code == 409
    with tracker.session() as conn:
        record = conn.execute("SELECT * FROM applications").fetchone()
        detail = conn.execute("SELECT * FROM tracker_details WHERE app=?", (record["id"],)).fetchone()
        assert record["applied_at"] and detail["receipt"] == "TEST-817" and detail["sha"] == data["pdf_sha256"]


def test_explicit_negative_check_allows_another_attempt(owner):
    job = owner.seed()
    first = owner.prepare(job)
    assert owner.post("reserve", **first).is_success
    attempt = owner.post("status", job=job).json()["attempt"]
    result = owner.post("resolve", job=job, attempt=attempt, checked=True, outcome="not_sent")
    assert result.json()["state"] == "not_sent"
    assert owner.post("reserve", **first).status_code == 409
    assert owner.prepare(job)["target"] == first["target"]


def test_autofill_to_tracker_recovery_on_phone(owner, chromium):
    from urllib.parse import urlencode, urlsplit

    pw = pytest.importorskip("playwright.sync_api")
    job = owner.seed()
    failures = []

    def serve(route):
        req = route.request
        if urlsplit(req.url).netloc != "localhost":
            failures.append(req.url)
            return route.abort()
        result = owner.client.request(req.method, req.url, headers=req.headers, content=req.post_data_buffer)
        route.fulfill(status=result.status_code, body=result.content,
                      content_type=result.headers.get("content-type", "application/octet-stream"))

    with pw.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 375, "height": 810})
            page.on("pageerror", lambda err: failures.append(str(err)))
            page.route("**/*", serve)
            page.goto("http://localhost/autofill?" + urlencode({"job": job}))
            pw.expect(page.locator("#portal-enable")).not_to_be_checked()
            page.locator("#portal-enable").check()
            page.locator("#prepare").click()
            pw.expect(page.locator("#portal-cancel")).to_be_visible()
            packet = page.evaluate("JSON.parse(document.querySelector('#roletrail-autofill-packet').textContent)")
            assert packet["portal"]["version_id"] and not page.evaluate("document.documentElement.scrollWidth > innerWidth")
            assert owner.post("reserve", job=job, **packet["portal"], expires_at=packet["expires_at"],
                              target=packet["target"], form_sha256="a" * 64).is_success
            page.goto("http://localhost/tracker")
            page.get_by_text("Check submission in Autofill").click()
            pw.expect(page.locator("#portal-record")).to_be_disabled()
            page.locator("#portal-result [value=confirmed]").check()
            page.locator("#portal-receipt").fill("FICTITIOUS-CODE")
            page.locator("#portal-record").click()
            pw.expect(page.locator("#portal-note")).to_contain_text("Application recorded")
            page.reload()
            pw.expect(page.locator("#portal-note")).to_contain_text("Application recorded")
            assert not failures
        finally:
            browser.close()
