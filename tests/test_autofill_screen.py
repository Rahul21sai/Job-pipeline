"""Verify the workspace's job handoff with local, fictional data."""

import json
import os
import shutil
import sqlite3
import subprocess
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, database, store
from jobfinder.discover.base import JobPosting
from jobfinder.web import app


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "autofill.db")
    supported = JobPosting("greenhouse:fern", "Fern & Vale", "Engineer <Backend>", "Bengaluru",
                           "https://job-boards.greenhouse.io/fern/jobs/431", board_posting_id="431")
    manual = JobPosting("workday:fern", "Fern & Vale", "Software Engineer", "Bengaluru",
                        "https://fern.wd5.myworkdayjobs.com/jobs/abc", board_posting_id="abc")
    with store.session() as conn:
        store.save_market_catalog(conn, [supported, manual], personal_fingerprints=set())
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    jobs = client.get("/api/catalog/jobs?view=all").json()["jobs"]
    ids = {job["title"]: job["id"] for job in jobs}
    return client, ids["Engineer <Backend>"], ids["Software Engineer"]


def test_exact_vacancy_and_manual_fallback(workspace):
    client, supported, manual = workspace
    profiles = client.get("/autofill")
    assert profiles.status_code == 200
    assert '<a href="/autofill" aria-current="page"' in profiles.text
    assert "Contact profile" in profiles.text
    assert 'data-supported=' not in profiles.text
    assert '<a href="/autofill/extension.zip">' in profiles.text

    page = client.get("/autofill", params={"job": supported})
    assert page.status_code == 200
    assert page.headers["Cache-Control"] == "no-store"
    assert "<h2 id=\"opening-title\">Engineer &lt;Backend&gt;</h2>" in page.text
    assert "Fern &amp; Vale" in page.text
    assert 'data-supported="true"' in page.text
    assert "/resume?" + urlencode({"job": supported}) in page.text
    assert "/tracker?" + urlencode({"catalog_key": supported}) in page.text
    assert '<script id="roletrail-autofill-packet" type="application/json"></script>' in page.text

    fallback = client.get("/autofill", params={"job": manual})
    assert fallback.status_code == 200
    assert 'data-supported="false"' in fallback.text
    assert 'href="https://fern.wd5.myworkdayjobs.com/jobs/abc"' in fallback.text
    assert "Open original posting" in fallback.text
    assert client.get("/autofill", params={"job": "unknown"}).status_code == 404
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0


def test_hosted_form_offers_copy_instead_of_local_extension(workspace, monkeypatch):
    local, supported, _ = workspace
    params = {"job": supported}
    assert "Local workspace" in local.get("/autofill", params=params).text
    origin = "https://roletrail.test"
    for key, value in {
        "JF_HOSTED": "1", "JF_AUTH_MODE": "vercel", "VERCEL": "1",
        "JF_VERCEL_PROTECTION": "all", "JF_ALLOWED_ORIGINS": origin,
        "TURSO_DATABASE_URL": "libsql://fixture.invalid", "TURSO_AUTH_TOKEN": "fixture-token",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(database, "connect", lambda path: sqlite3.connect(path))
    hosted = TestClient(app, base_url=origin)
    page = hosted.get("/autofill", params=params)
    assert page.status_code == 200
    assert "Private cloud workspace" in page.text
    assert "in your private cloud database" in page.text
    assert "on this computer" not in page.text
    assert 'data-supported="false"' in page.text and "Manual application" in page.text
    assert "Use Copy" in page.text and "Open original posting" in page.text
    assert 'id="prepare"' not in page.text and "/autofill/extension.zip" not in page.text
    assert "Use prepared application" not in page.text


def test_only_latest_approved_printable_pdf_is_offered(workspace):
    client, supported, _ = workspace
    params = {"job": supported}
    headers = {"Origin": "http://localhost", "X-RoleTrail": "local"}
    endpoint = "/api/resume/versions"

    def save(master, base=None):
        result = client.post(endpoint, headers=headers, json={
            "job": supported, "master": master, "jd": "Python", "base_id": base,
        })
        result.raise_for_status()
        return result.json()["id"]

    def approve(version):
        client.post(f"{endpoint}/{version}/approve", headers=headers, json={"reviewed": True}).raise_for_status()

    first = save("Morgan Example\n- Built Python services.")
    approve(first)
    link = f"{endpoint}/{first}/download/pdf"
    assert link in client.get("/autofill", params=params).text
    assert client.get(link).status_code == 200
    second = save("Morgan Example\n" + "- Built Python services.\n" * 90, first)
    draft = client.get("/autofill", params=params).text
    assert "Review the latest draft" in draft and link not in draft
    approve(second)
    blocked = client.get("/autofill", params=params).text
    assert "PDF unavailable" in blocked and "exceeds one page" in blocked
    assert "Download approved PDF" not in blocked and "Open résumé studio" in blocked
    assert client.get(f"{endpoint}/{second}/download/pdf").status_code == 422


def test_browser_copy_and_explicit_staging(workspace, tmp_path):
    chromium = os.environ.get("CHROMIUM") or shutil.which("chromium") or shutil.which("google-chrome")
    if not chromium:
        pytest.skip("Chromium unavailable")
    client, supported, _ = workspace
    values = {"first": "Fern", "email": "fern@example.test"}
    headers = {"Origin": "http://localhost"}
    assert client.post("/api/autofill/profile", json={"values": values}, headers=headers).status_code == 200
    response = client.post("/api/autofill/packet", json={"job": supported}, headers=headers)
    assert response.status_code == 200
    page = client.get("/autofill", params={"job": supported})
    assert values["email"] not in page.text
    # Use real DOM and the app-rendered page with stubbed fetch and clipboard
    # so the browser fixture never reaches the network or desktop clipboard.
    transport = """
<script>
const copied = [];
let rejectCopy = false;
let packetRequests = 0;
Object.defineProperty(navigator, "clipboard", {value:{async writeText(value) {
  if (rejectCopy) throw new Error("unavailable");
  copied.push(value);
}}});
window.fetch = async url => {
  if (url === "/api/autofill/capture") {
    return {ok:true, json:async () => ({id:12, added:true, posting_id:"123", posting_url:"https://boards.greenhouse.io/acme/jobs/123"})};
  }
  if (url === "/api/research/signals/12/opening") {
    return {ok:true, json:async () => ({added:true, catalog_id:"sample"})};
  }
  if (url.endsWith("/packet")) {
    packetRequests++;
    return {ok:true, json:async () => (PACKET)};
  }
  return {ok:true, json:async () => (PROFILE)};
};
</script>
""".replace("PACKET", json.dumps(response.json()).replace("<", r"\u003c")).replace(
        "PROFILE", json.dumps({"values": values}))
    scenario = """
<output id="fixture-status">RUNNING</output>
<script>
const check = (condition, label) => {
  if (!condition) throw new Error(label);
};
const settle = () => new Promise(resolve => setTimeout(resolve, 0));
const stage = document.querySelector("#roletrail-autofill-packet");
const email = document.querySelector("input[name=email]");
const copy = document.querySelector('button[aria-label="Copy saved email"]');
const prepare = document.querySelector("#prepare");
(async () => {
  await settle();
  check(email.value === "fern@example.test", "load");
  check(!stage.textContent && packetRequests === 0 && !copied.length, "no automatic sharing");
  copy.click();
  await settle();
  check(copied.length === 1 && copied[0] === email.value, "copy exactly one field");
  rejectCopy = true;
  copy.click();
  await settle();
  check(document.activeElement === email && document.querySelector("#profile-status").textContent.includes("Copy command"), "manual copy fallback");
  prepare.click();
  await settle();
  check(packetRequests === 1 && JSON.parse(stage.textContent).values.email === email.value, "explicit staging");
  check(!document.querySelector("#prepared").hidden, "visible field review");
  email.value = "different@example.test";
  email.dispatchEvent(new Event("input", {bubbles:true}));
  check(copy.disabled && prepare.disabled && !stage.textContent, "dirty values clear packet");

  const field = key => document.getElementById("capture-" + key);
  const enter = (key, value) => {
    field(key).value = value;
    field(key).dispatchEvent(new Event("input", {bubbles:true}));
  };
  const preview = text => {
    enter("paste", text);
    field("preview").click();
  };
  const first = JSON.stringify({schema:"roletrail.capture.v1", url:"https://boards.greenhouse.io/acme/jobs/123",
    title:"Engineer", company:"Acme", location:"Delhi", requirements:"Java"});
  const empty = (...names) => names.every(name => !field(name).value);
  preview(first);
  check(field("requirements").value === "Java" && field("extra").open, "preview public details");
  enter("url", "https://boards.greenhouse.io/other/jobs/456");
  check(empty("company","title","location","requirements"), "a different job clears details");
  preview(first);
  field("save").click();
  await settle();
  field("confirm").click();
  check(!field("add").disabled, "explicit confirmation");
  preview("A".repeat(3100));
  check(empty("url","company","title","location") && field("add").disabled && !field("confirm").checked,
    "a new description clears the previous identity and confirmation");
  check(field("status").textContent.includes("3,000"), "truncation disclosed");
  enter("url", "https://boards.greenhouse.io/other/jobs/456");
  check(field("requirements").value.length === 3000, "manual URL preserves fresh description");
  preview(first);
  field("save").click();
  await settle();
  field("confirm").click();
  field("add").click();
  await settle();
  check(empty("url","company","title","location","requirements") && !field("job").hidden,
    "successful snapshot clears the previous job");
  document.querySelector("#fixture-status").textContent = "ok";
})().catch(error => { document.querySelector("#fixture-status").textContent = error.message; });
</script>
"""
    fixture = tmp_path / "browser.html"
    fixture.write_text(page.text.replace("</head>", transport + "</head>")
                       .replace("</body>", scenario + "</body>"), encoding="utf-8")
    run = subprocess.run(
        [chromium, "--headless", "--no-sandbox", "--disable-dev-shm-usage",
         "--disable-background-networking", "--virtual-time-budget=2000", "--dump-dom",
         f"--user-data-dir={tmp_path / 'chromium'}", fixture.as_uri()],
        capture_output=True, text=True, timeout=30, check=True,
    )
    result = next((line for line in run.stdout.splitlines() if line.startswith("<output ")), "")
    assert result == '<output id="fixture-status">ok</output>'
