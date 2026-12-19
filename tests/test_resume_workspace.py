"""Exercise the private résumé workspace through the real app with fictional data."""

import io
import json
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from jobfinder import config, private_pack, resume_workspace, store
from jobfinder.web import app

MASTER = "Zoë Vale\nzoe@example.test\nExperience\nTeam Fern · 2024–2025\n- Built Python APIs.\n- Maintained conference schedules."
JD = "Design services in Python and SQL."
BASE = "/api/resume/versions"
HEADERS = {"Origin": "http://localhost", "X-RoleTrail": "local"}


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "pilot.db")
    data = {"company": "Fictional Pearl", "title": "Backend Engineer",
            "official_url": "https://example.test/vacancies/AF12", "posting_id": "AF12",
            "source_seen_at": "2026-01-02", "requirements": JD, "location": "Bengaluru"}
    with store.session() as conn:
        private_pack.opening_rows(conn, [(2, data)])
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    jobs = client.get("/api/catalog/jobs?view=all").json()["jobs"]
    return client, jobs[0]["id"]


def prepare(client, job, **changes):
    payload = {"job": job, "master": MASTER, "jd": JD, **changes}
    return client.post(BASE, json=payload, headers=HEADERS)


def approve(client, version):
    return client.post(f"{BASE}/{version}/approve", json={"reviewed": True}, headers=HEADERS)


def test_imported_to_approved_pdf_and_private_revision(studio):
    client, job = studio
    initial = client.get("/resume", params={"job": job})
    assert initial.status_code == 200
    assert initial.headers["Cache-Control"] == "no-store"
    assert JD in initial.text
    version = prepare(client, job).json()
    id1 = version["id"]
    assert version["source"]["title"] == "Backend Engineer"
    assert version["draft"] == MASTER.removesuffix("\n- Maintained conference schedules.")
    assert version["before"] == version["after"] == 50
    assert version["evidence"] == {"Python": 5}
    assert version["missing"] == ["SQL"]
    assert not version["pdf_problem"]
    assert client.get(f"{BASE}/{id1}/download/pdf").status_code == 409
    assert prepare(client, job).json()["id"] == id1
    assert approve(client, id1).json()["approved_at"] == approve(client, id1).json()["approved_at"]

    pdf = client.get(f"{BASE}/{id1}/download/pdf")
    assert pdf.headers["content-type"] == "application/pdf"
    pages = PdfReader(io.BytesIO(pdf.content)).pages
    assert len(pages) == 1
    assert pages[0].extract_text().strip() == version["draft"]
    assert client.get(f"{BASE}/{id1}/download/txt").content == version["draft"].encode()
    assert client.get("/api/resume/master").json()["master"] == MASTER

    changes = {"base_id": id1, "draft": MASTER}
    second = prepare(client, job, **changes).json()
    assert second["id"] != id1 and second["approved_at"] is None
    assert client.get(f"{BASE}/{second['id']}/download/pdf").status_code == 409
    assert approve(client, id1).status_code == 409
    assert prepare(client, job, **changes).json()["id"] == second["id"]
    assert prepare(client, job, base_id=id1, draft=MASTER.replace("- Built Python APIs.\n", "")).status_code == 409
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM resume_versions").fetchone()[0] == 2
    assert "Fictional Pearl" in client.get("/resume").text


def _studio_state(client, job):
    markup = client.get("/resume", params={"job": job}).text
    return json.loads(re.search(r'<script id="initial" type="application/json">(.*?)</script>', markup).group(1))


def _changed_posting(client, job):
    saved = prepare(client, job, jd="Manually verified Python requirements").json()
    approve(client, saved["id"]).raise_for_status()
    assert not _studio_state(client, job)["posting_changed"]
    with store.session() as conn:
        conn.execute("""UPDATE private_opening_evidence SET evidence =
                     json_set(evidence, '$.requirements', 'Updated Python and SQL requirements')""")
    return _studio_state(client, job)


def test_approval_rechecks_posting_after_tab_opened(studio):
    client, job = studio
    version = prepare(client, job).json()["id"]
    with store.session() as conn:
        conn.execute("""UPDATE private_opening_evidence SET evidence =
                     json_set(evidence, '$.requirements', 'Minimum 8 years of experience')""")
    assert approve(client, version).status_code == 409
    assert not client.get(f"{BASE}/{version}").json()["approved_at"]


def test_material_change_keeps_manual_description_until_new_draft(studio):
    client, job = studio
    data = _changed_posting(client, job)
    assert data["posting_changed"]
    assert data["latest"]["jd"] == "Manually verified Python requirements"
    assert data["default_jd"] == "Updated Python and SQL requirements"
    result = prepare(client, job, base_id=data["latest"]["id"], jd=data["default_jd"]).json()
    assert not result["approved_at"]
    assert not _studio_state(client, job)["posting_changed"]
    assert client.get(f"{BASE}/{data['latest']['id']}").json()["jd"] == data["latest"]["jd"]


def test_studio_switch_preserves_both_unsaved_texts(studio):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    data = _changed_posting(*studio)
    script = (resume_workspace._UI / "resume_workspace.js").read_text(encoding="utf-8")
    harness = """
const assert = require('node:assert/strict');
const {data, script} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const element = () => ({append(){}, replaceChildren(){}, focus(){}, addEventListener(k, f){this[k] = f;}});
const fields = {};
const get = id => fields[id] ??= element();
get('initial').textContent = JSON.stringify(data);
require('node:vm').runInNewContext(script, {document: {getElementById:get, createElement:element}});
assert.equal(get('posting-change').hidden, false);
assert.equal(get('downloads').hidden, true);
assert.equal(get('approve').disabled, true);
assert.equal(get('jd').value, data.latest.jd);
get('jd').value = 'custom edits';
get('swap-jd').click();
assert.equal(get('jd').value, data.default_jd);
get('jd').value = 'updated edits';
get('swap-jd').click();
assert.equal(get('jd').value, 'custom edits');
get('swap-jd').click();
assert.equal(get('jd').value, 'updated edits');
assert.equal(get('master').value, data.latest.master);
assert.equal(get('draft').value, data.latest.draft);
"""
    subprocess.run([node, "-e", harness], input=json.dumps({"data": data, "script": script}),
                   text=True, check=True, timeout=15)


def test_draft_rejects_new_claims_and_reassigned_employers(studio):
    client, job = studio
    injected = MASTER + "\n- Achieved a 90% savings in SQL."
    lost_header = MASTER.replace("Team Fern · 2024–2025\n", "")
    reordered = MASTER.replace("- Built Python APIs.\n- Maintained conference schedules.",
                               "- Maintained conference schedules.\n- Built Python APIs.")
    for draft in (injected, lost_header, reordered):
        res = prepare(client, job, draft=draft)
        assert res.status_code == 422 and "90%" not in res.text
    assert prepare(client, job, master="Hi\tthere\x00").status_code == 422
    assert prepare(client, job, master="X"*45_001).status_code == 422
    assert prepare(client, job, jd=" ").status_code == 422
    assert prepare(client, "not-a-captured-vacancy").status_code == 404


def test_agentic_ai_evidence_survives_a_python_job_description(studio):
    client, job = studio
    master = ("Morgan Example\n- Built Python services.\n"
              "- Developed MCP tool calling and agentic AI evals.\n- Organized meetups.")
    jd = "Build agents in Python with LLM, MCP, vector search, tool calling, OpenAI, agentic AI and evals."
    version = prepare(client, job, master=master, jd=jd).json()
    assert version["draft"] == master.removesuffix("\n- Organized meetups.")
    assert set(version["terms"]) == {
        "Python", "LLM", "MCP", "Vector search", "Tool calling", "OpenAI", "Agentic AI", "Evals",
    }
    assert set(version["missing"]) == {"LLM", "Vector search", "OpenAI"}
    assert version["evidence"]["MCP"] == 3


def test_no_supported_keyword_keeps_all_master_bullets(studio):
    client, job = studio
    assert prepare(client, job, jd="MCP and OpenAI").json()["draft"] == MASTER


def test_suggestion_keeps_context_for_each_role_and_project(studio):
    client, job = studio
    first = "Earlier role\n- Streamlined releases.\n\n- Maintained schedules."
    project = "Project Fern\n- Wrote the documentation."
    master = "\n".join([first, MASTER, project])
    version = prepare(client, job, master=master).json()
    assert version["draft"] == "\n".join([
        first.removesuffix("\n- Maintained schedules."),
        MASTER.removesuffix("\n- Maintained conference schedules."), project,
    ])
    assert version["missing"] == ["SQL"]
    assert not version["pdf_problem"]


def test_approval_and_cross_origin_guards(studio):
    client, job = studio
    remote = TestClient(app, base_url="http://localhost", client=("192.0.2.1", 50000))
    assert remote.get("/api/resume/master").status_code == 403
    assert remote.get("/resume", params={"job": job}).status_code == 403
    data = {"job": job, "master": MASTER, "jd": JD}
    for headers in ({"Origin": "http://elsewhere.test", "X-RoleTrail": "local"},
                    {"Origin":"http://localhost"}, {"X-RoleTrail":"local"}):
        assert client.post(BASE, headers=headers, json=data).status_code == 403
    assert client.post(BASE, headers=HEADERS, data={"master":"private"}).status_code == 415
    assert client.post(BASE, headers={**HEADERS, "Content-Type":"application/json"},
                       content=b"x" * (513*1024)).status_code == 413
    secret = "private fictional text </script><script>alert(1)</script>"
    item = prepare(client, job, master=secret + "\n- Release checklist.", jd="Review documents.").json()
    assert item["before"] is None and item["after"] is None and item["terms"] == []
    assert secret not in client.get("/resume", params={"job": job}).text
    assert client.post(f"{BASE}/{item['id']}/approve", headers=HEADERS,
                       json={"reviewed": False}).status_code == 422


@pytest.mark.parametrize("master", ["Ananya राव\n- Built Python APIs.",
                                    "Alex Finch\n" + "\n".join(f"Project {i}" for i in range(90)),
                                    "Alex Finch\n" + "x" * 500])
def test_unsupported_layout_preserves_facts_in_text(studio, master):
    client, job = studio
    version = prepare(client, job, master=master).json()
    assert version["pdf_problem"]
    approve(client, version["id"]).raise_for_status()
    base = f"{BASE}/{version['id']}/download/"
    assert client.get(base+"pdf").status_code == 422
    assert client.get(base+"txt").content == master.encode()


def test_pdf_readback_preserves_wrapped_words_and_contact_details(studio):
    client, job = studio
    master = ("Zoë Vale\nzoe@example.test\t+1 202 555 0100\n\n"
              "- Built Python services for support teams and improved recovery time "
              "with repeatable integration tests for C++ and .NET adapters.")
    version = prepare(client, job, master=master).json()
    assert not version["pdf_problem"]
    approve(client, version["id"]).raise_for_status()
    pdf = client.get(f"{BASE}/{version['id']}/download/pdf")
    page = PdfReader(io.BytesIO(pdf.content)).pages[0]
    recovered = page.extract_text()
    assert len(recovered.strip().splitlines()) > len(master.splitlines()) - 1
    assert recovered.split() == master.split()


@pytest.mark.parametrize("fault", ["reordered", "missing", "unreadable"])
def test_export_with_corrupt_reading_order_preserves_approved_text(studio, monkeypatch, fault):
    client, job = studio
    version = prepare(client, job).json()
    assert not approve(client, version["id"]).json()["pdf_problem"]
    render = resume_workspace._pdf

    def broken_render(rows):
        if fault == "unreadable":
            return b"%PDF-1.4\nbroken"
        if fault == "missing":
            return render(rows[1:])
        return render([rows[1], rows[0], *rows[2:]])

    monkeypatch.setattr(resume_workspace, "_pdf", broken_render)
    review = client.get(f"{BASE}/{version['id']}").json()
    assert review["pdf_problem"] and review["approved_at"]
    base = f"{BASE}/{version['id']}/download/"
    blocked = client.get(base + "pdf")
    assert blocked.status_code == 422
    assert blocked.json()["detail"] == review["pdf_problem"]
    assert client.get(base + "txt").content == version["draft"].encode()


def test_concurrent_edits_have_one_winner(studio):
    client, job = studio
    base = prepare(client, job).json()["id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(prepare, client, job, base_id=base, master=MASTER + addition)
                   for addition in ("\nEducation", "\nCertifications")]
        assert sorted(f.result().status_code for f in futures) == [200, 409]
    markup = client.get("/resume", params={"job": job}).text
    state = json.loads(re.search(r'<script id="initial" type="application/json">(.*?)</script>', markup).group(1))
    assert len(state["history"]) == 2


@pytest.mark.parametrize("employer_jd", [JD, "", "8 years of experience in SQL required"])
def test_resume_when_import_becomes_alias(studio, employer_jd):
    from jobfinder.discover.base import JobPosting

    client, _ = studio
    employer_id = "ea6e6012-eba0-49e5-ab89-b6369fc54867"
    ats = f"https://jobs.ashbyhq.com/fixture/{employer_id}"
    yc = "https://www.ycombinator.com/companies/fixture/jobs/abc123-software-engineer"
    with store.session() as conn:
        source = {"company": "Fixture", "title": "Software Engineer", "location": "Bengaluru",
                  "official_url": yc, "application_url": ats, "requisition_or_posting_id": "abc123",
                  "source_seen_at": "2026-01-03", "requirements": JD}
        private_pack.opening_rows(conn, [(3, source)])
    cards = client.get("/api/catalog/jobs?view=all").json()["jobs"]
    alias = next(job["id"] for job in cards if job["company"] == "Fixture")
    version = prepare(client, alias).json()
    assert version["source"]["url"] == yc
    direct = JobPosting("ashby:fixture", "Fixture", "Software Engineer", "Bengaluru", ats,
                        board_posting_id=employer_id, description=employer_jd)
    with store.session() as conn:
        store.upsert_job(conn, direct)
    assert direct.fingerprint != alias
    for key in (direct.fingerprint, alias):
        page = client.get("/resume", params={"job": key})
        data = json.loads(re.search(r'<script id="initial" type="application/json">(.*?)</script>', page.text).group(1))
        assert data["latest"]["id"] == version["id"]
    if employer_jd != JD:
        assert data["posting_changed"]
        assert approve(client, version["id"]).status_code == 409
        assert not client.get(f"{BASE}/{version['id']}").json()["approved_at"]
        return
    assert not data["posting_changed"]
    approve(client, version["id"]).raise_for_status()
    assert prepare(client, direct.fingerprint, base_id=version["id"], draft=MASTER).json()["approved_at"] is None
    historical = client.get(f"{BASE}/{version['id']}").json()
    assert historical["source"]["url"] == yc and historical["approved_at"]
