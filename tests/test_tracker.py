"""Owner-reported application events, versioned files and spreadsheet exports."""

import csv
from datetime import date, timedelta
import hashlib
import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from jobfinder import config, store, tracker as t
from jobfinder.tracker_web import router

SENT = "2025-01-01T12:00:00+05:30"
HEADER = {"X-Req-Radar": "tracker"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    api = FastAPI()
    api.include_router(router)
    with TestClient(api) as client:
        yield client


def external(client, company="ACME", role="Engineer", link="https://example.com/careers/1"):
    return client.post(
        "/api/tracker/add", headers=HEADER, data={"company": company, "role": role, "posting": link}
    )


def submit(client, ident, **fields):
    data = {"at": SENT, "channel": "referral", "source": "none"}
    return client.post(f"/api/tracker/{ident}/sent", headers=HEADER, data=data | fields)


def action(client, ident, kind, value):
    return client.post(
        f"/api/tracker/{ident}/action", headers=HEADER, data={"kind": kind, "value": value}
    )


def test_external_add_is_a_draft_then_sent_retries_are_not_double_counted(env):
    ident = external(env).json()["id"]
    assert external(env).json()["id"] == ident
    with t.session() as c:
        assert t.dashboard(c)["counts"] == dict(prepared=1, sent=0, replies=0, due=0)
    assert submit(env, ident, receipt="APP-42").status_code == 200
    assert submit(env, ident, receipt="DIFFERENT").status_code == 400
    with t.session() as c:
        r = t.row(c, ident)
        assert (r["applied_at"], r["receipt"], r["channel"]) == (
            "2025-01-01T06:30:00+00:00",
            "APP-42",
            "referral",
        )
        assert not r["resume_sha256"]
        assert t.dashboard(c)["counts"] == dict(prepared=0, sent=1, replies=0, due=0)
        assert any(e["event"] == "Submission recorded" for e in t.history(c, ident))


def test_generated_pdf_snapshot_survives_overwrite_and_delete(env, tmp_path):
    path = tmp_path / "master.pdf"
    payload = b"%PDF-1.4\nold version"
    path.write_bytes(payload)
    with store.session() as c:
        ident = store.record_application(c, company="A", role="AI", pdf_path=str(path))
    assert (
        submit(env, ident, source="prepared", posting="https://example.com/job").status_code == 200
    )
    path.write_bytes(b"%PDF-1.4\nreplaced")
    path.unlink()
    with t.session() as c:
        assert t.row(c, ident)["resume_sha256"] == hashlib.sha256(payload).hexdigest()
        assert t.row(c, ident)["job_url"] == "https://example.com/job"
    response = env.get(f"/api/tracker/{ident}/resume")
    assert response.content == payload
    assert response.headers["content-disposition"].endswith("master.pdf")


def test_upload_and_error_atomicity(env):
    ident = external(env).json()["id"]
    data = {"source": "upload", "at": SENT, "channel": "job_board"}
    for bad in (b"not a PDF", b"%PDF-" + b"X" * t.MAX_PDF):
        r = env.post(
            f"/api/tracker/{ident}/sent",
            headers=HEADER,
            data=data,
            files={"pdf": ("test.pdf", bad, "application/pdf")},
        )
        assert r.status_code == 400
    assert submit(env, ident, source="prepared").status_code == 400
    with t.session() as c:
        assert t.row(c, ident)["outcome"] == "prepared"
        assert not c.execute("SELECT count(*) FROM tracker_files").fetchone()[0]
    blob = b"%PDF-1.7\nhello"
    assert (
        env.post(
            f"/api/tracker/{ident}/sent",
            headers=HEADER,
            data=data,
            files={"pdf": ("../actual.pdf", blob, "application/pdf")},
        ).status_code
        == 200
    )
    assert env.get(f"/api/tracker/{ident}/resume").content == blob


def test_legacy_records_are_honest(env):
    with store.session() as c:
        ident = store.record_application(
            c, company="Before", role="Dev", outcome="screen", resume_version="legacy.tex"
        )
    with t.session() as c:
        assert t.dashboard(c)["counts"]["sent"] == 1
        assert not t.row(c, ident)["resume_sha256"]
    assert "date unavailable" in env.get(f"/tracker?id={ident}").text
    assert env.get(f"/api/tracker/{ident}/resume").status_code == 404


def test_due_scheduling_responses_and_closed_outcome(env):
    ident = external(env).json()["id"]
    assert action(env, ident, "schedule", "2025-01-07").status_code == 400
    assert submit(env, ident).status_code == 200
    assert action(env, ident, "schedule", "2025-01-07").status_code == 200
    with t.session() as c:
        assert t.dashboard(c, "2025-01-06")["due"] == []
        assert t.dashboard(c, "2025-01-07")["due"] == [ident]
    assert action(env, ident, "done", "email").status_code == 200
    assert action(env, ident, "done", "email").status_code == 400
    assert action(env, ident, "reply", "2024-01-07T08:00:00Z").status_code == 400
    assert action(env, ident, "reply", "2025-01-07T08:00:00Z").status_code == 200
    assert action(env, ident, "reply", "2025-01-08T08:00:00Z").status_code == 400
    assert action(env, ident, "schedule", "2025-02-01").status_code == 200
    assert action(env, ident, "stage", "rejected").status_code == 200
    assert action(env, ident, "schedule", "2025-02-02").status_code == 400
    with t.session() as c:
        assert t.dashboard(c)["counts"] == dict(prepared=0, sent=1, replies=1, due=0)
        assert t.row(c, ident)["follow_up"] is None
        assert any(e["detail"] == "email" for e in t.history(c, ident))


@pytest.mark.parametrize("raw", ["javascript:alert(1)", "https://foo:bar@example.com", "200", ""])
def test_unsafe_or_missing_link_cannot_be_added(env, raw):
    assert external(env, link=raw).status_code in (400, 422)


def test_input_escaped_and_exports_never_execute_formulas(env):
    ident = external(env, company="=1+1", role="<script>alert(1)</script>").json()["id"]
    assert submit(env, ident, receipt="  =4+4").status_code == 200
    html = env.get(f"/tracker?id={ident}").text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html
    csvrow = next(
        csv.DictReader(io.StringIO(env.get("/api/tracker/export.csv").content.decode("utf-8-sig")))
    )
    assert csvrow["company"] == "'=1+1" and csvrow["receipt"] == "'=4+4"
    wb = load_workbook(io.BytesIO(env.get("/api/tracker/export.xlsx").content))
    assert wb.sheetnames == ["Applications", "Activity"]
    assert wb["Applications"]["B2"].value == "=1+1"
    assert all(c.data_type != "f" for ws in wb for rr in ws for c in rr)
    assert wb["Activity"].max_row >= 3


def test_validation_and_csrf(env):
    assert (
        env.post(
            "/api/tracker/add", data={"company": "A", "role": "B", "posting": "https://example.org"}
        ).status_code
        == 403
    )
    ident = external(env).json()["id"]
    assert (
        submit(
            env, ident, at=(date.today() + timedelta(days=100)).isoformat() + "T12:00:00Z"
        ).status_code
        == 400
    )
    assert submit(env, ident, at="2024-11-30T12:00:00").status_code == 400
    assert submit(env, ident, channel="bad").status_code == 400
    assert submit(env, 9999).status_code == 404
    assert env.get("/tracker?id=9999").status_code == 404


def test_preapplication_outreach_reminder_is_never_counted_as_a_submission(env):
    ident = external(env).json()["id"]
    data = {"kind": "outreach", "value": "linkedin_connection", "at": SENT}
    for _ in range(2):
        assert env.post(f"/api/tracker/{ident}/action", headers=HEADER, data=data).is_success
    assert action(env, ident, "schedule", "2025-01-05").is_success
    with t.session() as c:
        assert t.dashboard(c, "2025-01-06")["counts"] == dict(prepared=1, sent=0, replies=0, due=1)
        assert (
            len([item for item in t.history(c, ident) if item["event"] == "Outreach logged"]) == 1
        )
    assert action(env, ident, "done", "linkedin").is_success
    assert action(env, ident, "reply", SENT).status_code == 400


def test_saved_discovered_job_preserves_exact_link_no_model_and_no_get_writes(env):
    from jobfinder.discover.base import JobPosting

    with store.session() as c:
        ident, _ = store.upsert_job(
            c,
            JobPosting(
                source="example",
                company="X",
                title="AI engineer",
                url="https://example.org/jobs?jobId=83",
            ),
        )
    assert env.get(f"/tracker?job_id={ident}").is_success
    with store.session() as c:
        assert not store.list_applications(c)

    def add():
        return env.post("/api/tracker/from-job", data={"job_id": ident}, headers=HEADER).json()[
            "id"
        ]

    app = add()
    assert add() == app
    with t.session() as c:
        assert t.row(c, app)["job_url"] == "https://example.org/jobs?jobId=83"
        assert t.dashboard(c)["counts"]["sent"] == 0


def test_recorded_path_outside_output_requires_intentional_upload(env, tmp_path, monkeypatch):
    outside = tmp_path / "elsewhere.pdf"
    outside.write_bytes(b"%PDF-unrelated")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "resumes")
    with store.session() as c:
        ident = store.record_application(c, company="A", role="dev", pdf_path=str(outside))
    response = submit(env, ident, source="prepared")
    assert response.status_code == 400 and "outside" in response.json()["detail"]
    with t.session() as c:
        assert t.row(c, ident)["outcome"] == "prepared"


def test_company_outreach_exports_as_separate_sheets_and_never_applications(env):
    from jobfinder import outreach

    with store.session() as c:
        ident = outreach.record(c, company="Example", role="AI Engineer", channel="HR email")
        outreach.update(c, ident, "Sent by me")
    wb = load_workbook(io.BytesIO(env.get("/api/tracker/export.xlsx").content))
    assert wb.sheetnames == ["Applications", "Activity", "Outreach", "Outreach history"]
    assert wb["Applications"].max_row == 1
    assert wb["Outreach"]["C2"].value == "Example" and wb["Outreach history"].max_row == 3
    with t.session() as c:
        assert t.dashboard(c)["counts"]["sent"] == 0
