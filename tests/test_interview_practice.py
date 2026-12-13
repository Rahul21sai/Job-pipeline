"""The interview session uses evidence from a real recorded submission only."""
import hashlib
import io

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from reportlab.pdfgen import canvas

from jobfinder import config, interview_practice as practice, store, tracker
from jobfinder.discover.base import JobPosting
from jobfinder.tracker_web import router

AT = "2025-12-12T00:50:00Z"
JD = "Build Kafka pipelines. Design reliable Java APIs. Deploy with Kubernetes."
PROJECT = "Built Kafka consumers serving 14 pipelines."
ROLE = "Backend Engineer"


def pdf(*lines):
    stream = io.BytesIO()
    page = canvas.Canvas(stream)
    for i, line in enumerate(lines):
        page.drawString(60, 720 - 16 * i, line)
    page.save()
    return stream.getvalue()


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "practice.db")
    api = FastAPI()
    api.include_router(router)
    with tracker.session(write=True) as conn:
        job, _ = store.upsert_job(conn, JobPosting(
            source="greenhouse:example", title=ROLE, company="Example", location="Bengaluru",
            description=JD, url="https://boards.greenhouse.io/example/jobs/1234", board_posting_id="1234"))
        app = tracker.add_discovered(conn, job)
    with TestClient(api, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        yield client, app


def submit(app, data=None, **kwargs):
    with tracker.session(write=True) as conn:
        tracker.record_sent(conn, app, at=AT, channel="careers_page",
                            source="upload" if data else "none", uploaded=data, **kwargs)


def test_practice_requires_owner_and_confirmed_submission(desk):
    client, app = desk
    path = f"/tracker/{app}/practice"
    assert path not in client.get(f"/tracker?id={app}").text
    assert client.get(path).status_code == 409
    assert client.get("/tracker/70/practice").status_code == 404
    assert client.get(path, headers={"Host": "other.test"}).status_code == 403


def test_session_is_anchored_to_original_bytes_and_saved_description(desk):
    client, app = desk
    data = pdf("person@example.org", PROJECT, "Designed Java APIs.", "Built <script>bad()</script>")
    submit(app, data)
    path = f"/tracker/{app}/practice"
    with tracker.session(write=True) as conn:
        tracker.action(conn, app, "stage", "screen")
    markup = client.get(f"/tracker?id={app}").text
    assert path in markup and "Prepare for screening" in markup
    result = client.get(path)
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert PROJECT in result.text and "person@example.org" not in result.text
    assert result.text.count("<article ") == 6 and "Evidence gap" in result.text
    assert hashlib.sha256(data).hexdigest()[:12] in result.text
    assert "Build Kafka pipelines." in result.text
    with tracker.session(write=True) as conn:
        conn.execute("UPDATE jobs SET description='Develop agentic tools.'")
        conn.execute("CREATE TABLE resume_versions(id INTEGER PRIMARY KEY, master TEXT)")
        conn.execute("INSERT INTO resume_versions VALUES(1, 'Built new model evaluation workflows.')")
        tracker.action(conn, app, "stage", "interview")
    assert client.get(path).text == result.text
    assert "Prepare for interview" in client.get(f"/tracker?id={app}").text
    with tracker.session() as conn:
        assert tracker.row(conn, app)["outcome"] == "interview"


@pytest.mark.parametrize("bad", [None, b"%PDF-invalid", pdf()])
def test_missing_unreadable_or_empty_pdf_still_supports_generic_practice(desk, bad):
    client, app = desk
    submit(app, bad)
    result = client.get(f"/tracker/{app}/practice")
    assert result.status_code == 200
    assert "No readable submitted PDF" in result.text and "Event delivery" in result.text
    assert "Evidence gap" not in result.text and "Submitted résumé" not in result.text


def test_tampered_file_and_mismatched_posting_never_yield_quotes(desk):
    client, app = desk
    submit(app, pdf(PROJECT), posting="https://example.org/jobs/other")
    with tracker.session(write=True) as conn:
        conn.execute("UPDATE tracker_files SET content=?", (pdf("Built a replacement system."),))
    text = client.get(f"/tracker/{app}/practice").text
    assert "No readable submitted PDF" in text and "replacement system" not in text
    assert "Saved role title" in text and "Build Kafka pipelines." not in text


def test_role_specific_and_project_prompts_escape_untrusted_text(desk):
    client, _ = desk
    with tracker.session(write=True) as conn:
        app = tracker.add_external(conn, "Acme", "Agentic AI <script>bad()</script>", "https://example.org")
    submit(app, pdf("Built <img src=x> for AI model evaluation."))
    text = client.get(f"/tracker/{app}/practice").text
    assert "Tool failures" in text and "Evaluation" in text
    assert "&lt;script&gt;bad()" in text and "<script>bad()" not in text
    assert "&lt;img src=x&gt;" in text and "<img src=x>" not in text


def test_followups_use_the_two_submitted_project_lines():
    lines = [PROJECT, "Deployed Python APIs on Kubernetes."]
    cards = practice.questions(ROLE, JD, "\n".join(lines))
    assert [card.kind for card in cards] == ["Technical"] * 3 + ["Project"] * 2 + ["Review"]
    assert {card.evidence for card in cards[3:5]} == set(lines)
    assert all(not card.evidence or card.evidence in lines for card in cards)
