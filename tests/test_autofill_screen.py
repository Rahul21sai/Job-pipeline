"""Verify the workspace's job handoff with local, fictional data."""

import json
import os
import shutil
import subprocess
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, store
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
