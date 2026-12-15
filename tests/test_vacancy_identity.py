"""Verify vacancy identity through the same imports and HTTP routes people use."""
import csv
import io
import zipfile
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from jobfinder import catalog, config, private_pack, store, vacancy_identity
from jobfinder.discover.base import JobPosting
from jobfinder.web import app

YC = "https://www.ycombinator.com/companies/acme/jobs/abc123-software-engineer"
ASHBY_ID = "11223344-5566-7788-99aa-bbccddeeff00"
ASHBY = "https://jobs.ashbyhq.com/acme/" + ASHBY_ID
JOB = JobPosting("ashby:acme", "Acme", "Software Engineer", "Bengaluru", ASHBY,
                 board_posting_id=ASHBY_ID)


def test_url_cache_only_reuses_public_listing_shapes_locally(monkeypatch):
    calls = []

    @vacancy_identity._cache_board_url
    def resolve(url):
        calls.append(url)
        return len(calls)

    monkeypatch.setenv("JF_HOSTED", "false")
    for link in (ASHBY, "https://job-boards.greenhouse.io/example/jobs/8123",
                 "https://example.com/careers?gh_jid=9876"):
        assert resolve(link) == resolve(link)
    for value in (None, [], "https://private.example/file", ASHBY + "?token=private",
                  ASHBY + "#application", ASHBY.replace("https://", "https://user@"),
                  "https://example.com/careers?gh_jid=9876&account=private"):
        assert resolve(value) != resolve(value)
    monkeypatch.setenv("JF_HOSTED", "true")
    assert resolve(ASHBY) != resolve(ASHBY)


@pytest.mark.parametrize("url", [ASHBY, ASHBY + "?source=another", YC, "", None,
                                 "https://example.com/careers?gh_jid=9876"])
def test_cached_posting_identity_and_alias_match_uncached_values(url):
    for resolver in (vacancy_identity._public_key, vacancy_identity.public_alias_url):
        assert resolver(url) == resolver.__wrapped__(url)


def import_snapshot(tmp, *, seen="2026-06-05", link=ASHBY, **changes):
    record = dict(company=JOB.company, title=JOB.title, location=JOB.location,
                  official_url=YC, requisition_or_posting_id="abc123", source_seen_at=seen,
                  requirements="Use Python", application_url=link)
    record.update(changes)
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=record)
    writer.writeheader()
    writer.writerow(record)
    archive = tmp / "snapshot.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr(private_pack.OPENINGS, stream.getvalue())
    private_pack.import_pack(archive, commit=True)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "pilot.db")
    return TestClient(app, base_url="http://localhost")


def direct(job=JOB):
    with store.session() as conn:
        return store.upsert_job(conn, job)[0]


def cards(client, **query):
    response = client.get("/api/catalog/jobs", params={"view": "all", **query})
    response.raise_for_status()
    return response.json()["jobs"]


@pytest.mark.parametrize("first", ["snapshot", "employer"])
def test_verified_copy_preserves_both_origins_bookmarks_and_receipts(client, tmp_path, first):
    if first == "snapshot":
        import_snapshot(tmp_path)
        saved_id = cards(client)[0]["id"]
        client.post(f"/api/catalog/jobs/{saved_id}/bookmark", json={"saved": True}).raise_for_status()
        job_id = direct()
    else:
        job_id = direct()
        saved_id = cards(client)[0]["id"]
        client.post(f"/api/catalog/jobs/{saved_id}/bookmark", json={"saved": True}).raise_for_status()
        import_snapshot(tmp_path)
    import_snapshot(tmp_path)
    assert len(cards(client)) == 1
    with store.session() as conn:
        app_id = store.record_application(conn, company=JOB.company, role=JOB.title, job_id=job_id)
        assert catalog.vacancy_aliases(conn, "Acme", ASHBY) == (tuple(sorted([ASHBY, YC])), False)
        assert catalog.vacancy_aliases(conn, "Acme", YC) == (tuple(sorted([ASHBY, YC])), False)
    result, = cards(client, saved=True)
    assert len(cards(client)) == 1
    assert result["id"] == JOB.fingerprint
    assert [row["id"] for row in cards(client, q="abc123")] == [JOB.fingerprint]
    detail = client.get(f"/api/catalog/jobs/{saved_id}").json()["job"]
    assert {item["url"] for item in detail["provenance"]} == {YC, ASHBY}
    assert detail["saved"] and not detail["identity_review"]
    assert len(detail["alias_ids"]) == 2
    for alias in detail["alias_ids"]:
        assert client.get(f"/api/catalog/jobs/{alias}").json()["job"]["id"] == JOB.fingerprint
        client.post(f"/api/catalog/jobs/{alias}/bookmark", json={"saved": True}).raise_for_status()
    with store.session() as conn:
        assert conn.execute("SELECT count(*) FROM catalog_bookmarks").fetchone()[0] == 1
    client.post(f"/api/catalog/jobs/{JOB.fingerprint}/bookmark", json={"saved": False}).raise_for_status()
    assert not cards(client, saved=True)
    with store.session() as conn:
        assert conn.execute("SELECT job_id FROM applications WHERE id=?", (app_id,)).fetchone()[0] == job_id


def test_stale_link_enriches_old_pack_without_replacing_recent_facts(client, tmp_path):
    import_snapshot(tmp_path, seen="2026-06-06", link="", requirements="Recent requirements")
    direct()
    assert len(cards(client)) == 2
    import_snapshot(tmp_path, seen="2026-06-05", requirements="Stale requirements")
    assert len(cards(client)) == 1
    with store.session() as conn:
        captured = conn.execute("SELECT * FROM private_opening_evidence").fetchone()
        assert captured["first_observed"] == "2026-06-05"
        assert captured["last_observed"] == "2026-06-06"
        assert "Recent requirements" in captured["evidence"]


def test_conflicting_direct_ids_same_url_stay_separate_and_hold_alias(client, tmp_path):
    direct()
    direct(replace(JOB, board_posting_id="different-employer-posting-id"))
    import_snapshot(tmp_path)
    values = cards(client)
    assert len(values) == 3
    assert all(value["identity_review"] for value in values)
    with store.session() as conn:
        assert catalog.vacancy_aliases(conn, "Acme", ASHBY) == ((), True)


@pytest.mark.parametrize("bad", [
    ASHBY + "?token=private",
    ASHBY.replace("jobs.ashbyhq.com", "jobs.ashbyhq.com.example"),
    ASHBY.replace("acme/", "different/"),
    "https://jobs.ashbyhq.com/acme",
    "https://example.com/redirect",
])
def test_unverified_candidates_do_not_merge_or_store_credentials(client, tmp_path, bad):
    direct()
    import_snapshot(tmp_path, link=bad)
    assert len(cards(client)) == 2
    with store.session() as conn:
        assert "token=private" not in conn.execute("SELECT evidence FROM private_opening_evidence").fetchone()[0]
        assert not catalog.vacancy_aliases(conn, "Acme", ASHBY)[0]


def test_same_employer_native_requisition_across_ats_and_different_employer(client):
    direct(JobPosting("oracle:acme", "Acme", "Backend Engineer", url="https://careers.example.org/job/80",
                      req_id="R-4201"))
    direct(JobPosting("workday:acme", "Acme", "Backend Engineer", url="https://acme.example.org/job/90",
                      req_id="R-4201"))
    direct(JobPosting("oracle:parallel", "Parallel", "Backend Engineer", url="https://parallel.example.org/job/80",
                      req_id="R-4201"))
    direct(JobPosting("workday:acme", "Acme", "Backend Engineer", url="https://acme.example.org/job/91",
                      req_id="R-4202"))
    result = cards(client)
    assert len(result) == 3
    shared, = [item for item in result if item["source_count"] == 2]
    detail = client.get(f"/api/catalog/jobs/{shared['id']}").json()["job"]
    assert {s["source"] for s in detail["provenance"]} == {"oracle:acme", "workday:acme"}
    with store.session() as conn:
        urls, conflict = catalog.vacancy_aliases(conn, "Acme", "https://acme.example.org/job/90")
        assert len(urls) == 2 and not conflict
        assert catalog.vacancy_aliases(conn, "Parallel", "https://acme.example.org/job/90") == ((), False)


def test_one_board_fingerprint_retains_syndicated_source_history(client):
    employer = JobPosting("amazon", "Amazon", "Backend Engineer",
                          url="https://www.amazon.jobs/en/jobs/78321/engineer", req_id="78321")
    syndicated = replace(employer, source="rss:example", url=employer.url + "-early-copy")
    with store.session() as conn:
        store.save_market_catalog(conn, [syndicated, employer], personal_fingerprints=set())
    direct(employer)
    direct(syndicated)
    card, = cards(client)
    assert card["source"] == "amazon" and card["source_count"] == 2
    detail = client.get(f"/api/catalog/jobs/{card['id']}").json()["job"]
    assert {s["source"] for s in detail["provenance"]} == {"amazon", "rss:example"}
    with store.session() as conn:
        aliases, conflict = catalog.vacancy_aliases(conn, employer.company, syndicated.url)
        assert set(aliases) == {employer.url, syndicated.url} and not conflict


def test_unrecognized_query_cannot_turn_private_import_into_an_employer_alias(client, tmp_path):
    direct()
    import_snapshot(tmp_path, link="", official_url=ASHBY + "?token=private",
                    requisition_or_posting_id=ASHBY_ID)
    items = cards(client)
    assert len(items) == 2
    assert next(row for row in items if row["source"] == "private_pack")["identity_review"]
    with store.session() as conn:
        assert "token=private" not in conn.execute("SELECT evidence FROM private_opening_evidence").fetchone()[0]


def test_conflicting_publisher_destinations_stay_reviewable_after_replay(client, tmp_path):
    other_id = "12345678-aaaa-bbbb-cccc-123456789abc"
    other_url = ASHBY.replace(ASHBY_ID, other_id)
    direct()
    direct(replace(JOB, url=other_url, board_posting_id=other_id))
    import_snapshot(tmp_path)
    assert len(cards(client)) == 2
    import_snapshot(tmp_path, link=other_url)
    import_snapshot(tmp_path)
    assert len(cards(client)) == 3
    with store.session() as conn:
        index = catalog.vacancy_alias_index(conn)
        for link in (YC, ASHBY, other_url):
            assert index.lookup(JOB.company, link) == ((), True)
