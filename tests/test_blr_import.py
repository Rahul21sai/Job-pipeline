from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from jobfinder import blr_import, config, store
from jobfinder.discover.base import JobPosting
from jobfinder.web import app

JOB_URL = "https://jobsinblr.in/job/421/example-backend-role"
DETAIL = """jobsinblr.in
Get an AI to apply for you
← Back to jobs

Example Works

Backend Engineer <script>alert(1)</script>
Experience
2–4 yrs
Salary
Not disclosed
Work mode
In office
Location
Bengaluru
Job type
Full time
Posted
2 days ago
Apply with AI agent
Original job posting
Skills they ask for
Python
SQL
About the role
Build database tools.
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    with TestClient(app, base_url="http://localhost") as client:
        yield client


def preview_token(response):
    assert response.status_code == 200, response.text
    return re.search(r'name="token" value="([\w-]+)"', response.text)[1]


def test_catalog_links_to_import_form(client):
    assert 'href="/jobs/import"' in client.get("/jobs").text
    response = client.get("/jobs/import")
    assert response.status_code == 200
    assert 'action="/jobs/import/preview"' in response.text


def test_detail_preview_escapes_input_and_only_commit_persists(client):
    action = {"text": DETAIL, "url": JOB_URL}
    response = client.post("/jobs/import/preview", data=action)
    token = preview_token(response)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text
    assert "<script>" not in response.text
    assert "default-src 'none'" in response.headers["content-security-policy"]
    with store.session() as conn:
        assert not conn.execute("SELECT * FROM market_catalog").fetchall()
    response = client.post("/jobs/import/commit", data={"token": token})
    assert "Imported 1 listing" in response.text
    with store.session() as conn:
        row = conn.execute("SELECT * FROM market_catalog").fetchone()
        assert row["url"] == JOB_URL
        assert row["fingerprint"] == "jobsinblr:421"
        assert row["employment_type"] == "Full time"
        assert row["workplace_type"] == "OnSite"
        assert row["location"] == "Bengaluru"
        assert row["description"] == "Experience: 2–4 yrs\nSkills: Python, SQL\nBuild database tools."
        assert row["description_is_summary"] == 1
        assert row["source_expires_at"] is None
        assert not row["posted_at"]
        assert not store.list_jobs(conn)
    assert client.post("/jobs/import/commit", data={"token": token}).status_code == 400
    second = preview_token(client.post("/jobs/import/preview", data=action))
    assert "Imported 0 listing" in client.post("/jobs/import/commit", data={"token": second}).text


def test_saved_results_keep_unique_job_anchors_and_ignore_scripts(client):
    html = """<script>let a = '<a href="/job/999/script-job"><div>Hidden</div><h2>Hidden Job</h2></a>';</script>
        <a href="/job/7/product-designer"><div>Example Works</div><span>New</span><h2>Product Designer</h2></a>
        <a href="https://jobsinblr.in/job/7/new-slug"><div>Example Works</div><h2>Product Designer</h2></a>
        <a href="https://jobsinblr.in.evil.example/job/8/account-manager"><div>Example Works</div><h2>Account Manager</h2></a>
        <a href="/job/9/qa"><div>Figment Tech</div><h2>QA Engineer</h2></a>"""
    response = client.post("/jobs/import/preview", files={"html": ("list.html", html, "text/html")})
    token = preview_token(response)
    assert "2 listing(s)" in response.text
    assert "QA Engineer" in response.text
    assert "Hidden Job" not in response.text and "Account Manager" not in response.text
    assert "Imported 2 listing" in client.post("/jobs/import/commit", data={"token": token}).text


def test_saved_results_read_article_facts_around_title_only_links(client):
    html = """<section>
      <article>
        <div><span><img src="./logo.png"></span><div><div><p>Example Works</p><span>New</span></div>
        <h3><a href="/job/27/backend-engineer">Backend Engineer</a></h3></div></div>
        <ul><li>2–3 yrs</li><li>In office</li><li>Bengaluru</li><li><span>via</span></li></ul>
        <p>Build internal tools.</p><div><span>Agile, Java</span><span>Posted today</span></div>
        <div><a href="/job/27/backend-engineer">View details</a><button>Apply with agent</button></div>
      </article>
      <article>
        <div><p>Figment Tech</p>
        <h3><a href="https://jobsinblr.in/job/29/design-lead">Design Lead</a></h3></div>
        <ul><li>Remote</li><li><span>via another board</span></li></ul>
        <p>Design new products.</p><div><span>Posted yesterday</span></div>
        <a href="/job/29/design-lead">View details</a>
      </article>
      <article><p>Untrusted Company</p>
        <h3><a href="https://jobsinblr.in.other.example/job/30/test">Fake Job</a></h3>
      </article>
      </section>"""
    token = preview_token(client.post("/jobs/import/preview",
                                     files={"html": ("results.html", html, "text/html")}))
    assert "Imported 2 listing" in client.post("/jobs/import/commit", data={"token": token}).text
    with store.session() as conn:
        backend, design = conn.execute("SELECT * FROM market_catalog ORDER BY req_id").fetchall()
    assert backend["company"] == "Example Works"
    assert backend["title"] == "Backend Engineer"
    assert backend["url"] == "https://jobsinblr.in/job/27/backend-engineer"
    assert backend["location"] == "Bengaluru"
    assert backend["workplace_type"] == "OnSite"
    assert backend["description"] == "Experience: 2–3 yrs\nSkills: Agile, Java\nBuild internal tools."
    assert not backend["posted_at"]
    assert design["workplace_type"] == "Remote"
    assert not design["location"]
    assert design["description"] == "Design new products."


def test_saved_detail_with_same_display_as_employer_is_retained(client):
    with store.session() as conn:
        store.upsert_job(conn, JobPosting(
            "greenhouse:example", "Example Works", "Backend Engineer",
            location="Bengaluru, India", url="https://boards.greenhouse.io/example/jobs/42"))
    text = DETAIL.replace(" <script>alert(1)</script>", "")
    html = "<main>" + "".join(f"<p>{line}</p>" for line in text.splitlines()) + "</main>"
    token = preview_token(client.post("/jobs/import/preview", data={"url": JOB_URL},
                                     files={"html": ("detail.html", html, "text/html")}))
    assert "Imported 1 listing" in client.post("/jobs/import/commit", data={"token": token}).text
    with store.session() as conn:
        assert len(store.list_jobs(conn)) == 1
        assert conn.execute("SELECT count(*) FROM market_catalog").fetchone()[0] == 1
    jobs = client.get("/api/catalog/jobs?view=all").json()["jobs"]
    assert len(jobs) == 2
    assert next(j for j in jobs if j["source"] == "jobsinblr")["identity_review"]


@pytest.mark.parametrize("url", [
    "http://jobsinblr.in/job/3/title", "https://jobsinblr.in@evil.example/job/3/title",
    "https://jobsinblr.in:443/job/3/title", "https://jobsinblr.in/job/3/title#x",
    "https://jobsinblr.in/job/3/title?next=/", "/job/3/title", "https://jobsinblr.in/job/%33/title",
])
def test_strict_detail_url(client, url):
    assert client.post("/jobs/import/preview", data={"url": url, "text": DETAIL}).status_code == 400


def test_empty_client_shell_and_size_limit(client):
    empty = {"html": ("shell.html", "<main></main>", "text/html")}
    response = client.post("/jobs/import/preview", files=empty)
    assert response.status_code == 400 and "copy its visible text" in response.text
    large = {"html": ("large.html", "x" * blr_import._MAX_INPUT, "text/html")}
    assert client.post("/jobs/import/preview", files=large).status_code == 413
