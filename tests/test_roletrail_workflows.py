"""Private research intake, manual outreach, and Excel review workflows."""

import csv
import io
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from jobfinder import config, leads, market, market_web, private_pack, store, tracker_web
from jobfinder.discover.base import JobPosting

LOCAL = {"X-RoleTrail": "local"}


@pytest.fixture
def local_app(tmp_path, monkeypatch):
    db = tmp_path / "local.db"
    monkeypatch.setattr(config, "DB_PATH", db)
    app = FastAPI()
    app.include_router(leads.router)
    app.include_router(market_web.router)
    app.include_router(tracker_web.router)
    return TestClient(app), db


def opening_zip():
    fields = (
        "company",
        "title",
        "official_url",
        "posting_id",
        "location",
        "source_seen_at",
        "role_group",
        "requirements",
        "eligibility_review",
        "review_priority",
    )
    base = "https://example.org/careers"
    output = io.StringIO(newline="")
    csv.writer(output).writerows(
        (
            fields,
            (
                "Example Systems",
                "Backend Engineer",
                base + "#jobs/2",
                "BE-2",
                "Bengaluru",
                "2026-12-08",
                "Backend",
                "=6*7",
                "Confirm hybrid days.",
                "High",
            ),
            (
                "Example Systems",
                "Backend Engineer",
                base + "#jobs/1",
                "BE-1",
                "Bengaluru",
                "2026-12-07",
                "Backend",
                "Build Python services and own PostgreSQL migrations. " * 8,
                "Confirm the experience requirement.",
                "Medium",
            ),
            (
                "Example Systems",
                "Senior SDET",
                base + "#jobs/3",
                "QA-3",
                "Bengaluru",
                "2026-12-08",
                "Quality assurance",
                "Test automation",
                "",
                "High",
            ),
        )
    )
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr(private_pack.OPENINGS, output.getvalue())
        handle.writestr("contacts.csv", "email\nprivate@example.org\n")
    return archive.getvalue()


def test_zip_preview_commit_and_review_queue_export(local_app):
    client, db = local_app
    payload = opening_zip()
    url = "/api/research/import-pack"
    assert client.post(url, content=payload).status_code == 403
    assert client.post(url, content=b"unsupported", headers=LOCAL).status_code == 422
    preview = client.post(url, content=payload, headers=LOCAL)
    assert preview.json()["mode"] == "preview"
    assert preview.json()["selected_files"] == [private_pack.OPENINGS]
    assert preview.json()["opening_evidence"]["added"] == 3
    assert not db.exists()

    commit = client.post(url + "?commit=true", content=payload, headers=LOCAL)
    assert commit.json()["mode"] == "committed"
    assert commit.json()["opening_evidence"]["added"] == 3
    assert (
        client.post(url, content=payload, headers=LOCAL).json()["opening_evidence"]["existing"] == 3
    )

    wb = load_workbook(io.BytesIO(client.get("/api/tracker/export.xlsx").content))
    assert wb.sheetnames == ["Applications", "Activity", "Review queue"]
    ws = wb["Review queue"]
    assert wb.active.title == ws.title
    assert ws.max_row == 3 and ws.freeze_panes == "C2"
    columns = {cell.value: cell.column_letter for cell in ws[1]}

    def column(label, n=2):
        return ws[f"{columns[label]}{n}"]

    assert column("Role").value == "Backend Engineer"
    assert column("Company").value == "Example Systems"
    assert column("Location").value == "Bengaluru"
    assert column("Role group").value == "Backend"
    assert column("Posting ID").value == "BE-2" and column("Posting ID", 3).value == "BE-1"
    assert column("Source URL").hyperlink.target == "https://example.org/careers#jobs/2"
    assert column("Source URL", 3).hyperlink.target == "https://example.org/careers#jobs/1"
    assert column("Last checked").value == "2026-12-08"
    assert column("Requirements").value == "=6*7" and column("Requirements").data_type == "s"
    assert column("Cautions").value == "Confirm hybrid days."
    assert column("Priority").value == "High"
    assert column("Requirements", 3).alignment.wrap_text and ws.row_dimensions[3].height > 40
    assert column("Stage").value == "To review"
    stage_rules = ws.data_validations.dataValidation
    assert len(stage_rules) == 1 and column("Stage").coordinate in stage_rules[0]
    assert "Ready to apply" in stage_rules[0].formula1
    assert column("Next action").value is None
    assert column("Next action date").number_format == "yyyy-mm-dd"
    assert wb["Applications"].max_row == 1

    data = {"company": "Another Company", "role": "SDE II", "posting": "https://example.org/job"}
    assert client.post("/api/tracker/add", headers={"X-RoleTrail": "tracker"}, data=data).is_success
    wb = load_workbook(io.BytesIO(client.get("/api/tracker/export.xlsx").content))
    assert wb.active.title == "Applications" and wb["Review queue"].max_row == 3


def test_outreach_uses_a_single_ask_and_logs_only_role_details(local_app):
    client, _ = local_app
    page = client.get("/outreach").text
    for field in (
        "proof-url",
        "message-reviewed",
        "copy-message",
        "profile-city",
        "profile-facts",
        "profile-reviewed",
        "copy-headline",
        "copy-about",
    ):
        assert f'id="{field}"' in page
    templates = client.get("/api/outreach").json()["templates"]
    assert all(
        template.count("?") == 1 and "{proof}" in template for template in templates.values()
    )
    assert "referring me for this role?" in templates["Referral request"]

    entry = {"company": "Example", "role": "AI Engineer", "channel": "Referral request"}
    assert client.post("/api/outreach", json=entry).status_code == 403
    report = client.post(
        "/api/outreach",
        headers=LOCAL,
        json=entry
        | {"name": "Private Name", "draft": "Private message", "proof_url": "https://example.org"},
    )
    ident = report.json()["id"]
    data = client.get("/api/outreach").json()
    assert len(data["rows"]) == 1
    row = data["rows"][0]
    assert set(row) == {"id", "job_id", "company", "role", "channel", "state", "due", "touched"}
    assert row["id"] == ident and row["state"] == "Drafted"
    assert client.post(
        f"/api/outreach/{ident}", headers={"X-Req-Radar": "local"}, json={"state": "Sent by me"}
    ).is_success


def test_candidate_markets_hide_expired_and_qa_roles_and_link_the_source(local_app):
    client, _ = local_app
    with store.session() as conn:
        for i, title, expires, gate in (
            (1, "Backend Engineer", None, "eligible"),
            (2, "Frontend Developer", 1, "eligible"),
            (3, "Senior SDET", None, "rejected"),
        ):
            job = JobPosting(
                "himalayas",
                "Example",
                title,
                "Remote - Worldwide",
                url=f"https://example.org/jobs/{i}",
                source_expires_at=expires,
            )
            job_id, _ = store.upsert_job(conn, job)
            store.set_eligibility(conn, job_id, gate, [])
    page = client.get("/markets").text
    assert 'href="https://example.org/jobs/1"' in page and "Backend Engineer" in page
    assert f'href="{market.HIMALAYAS_URL}" rel="noreferrer">Himalayas</a>' in page
    assert "Frontend Developer" not in page and "Senior SDET" not in page
    assert "Senior SDET" in client.get("/markets?gate=rejected").text
