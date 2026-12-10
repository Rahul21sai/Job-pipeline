"""Reconcile legacy Notion rows using a synthetic publisher and employer posting."""

from copy import deepcopy

import pytest

from jobfinder import connections, private_pack, store, tracker
from jobfinder.connection_providers import notion_properties
from jobfinder.discover.base import JobPosting
from tests.test_private_pack import archive, csv_bytes

pytest_plugins = ("tests.test_connections",)

COMPANY = "Acme"
TITLE = "Software Engineer I"
UID = "1f2d9a31-fdad-4df8-af06-2b57f83c9171"
ASHBY = f"https://jobs.ashbyhq.com/acme/{UID}"
YC = "https://www.ycombinator.com/companies/acme/jobs/ab123-engineer"


def vacancy(tmp_path, source_url=ASHBY):
    db = tmp_path / "pilot.db"
    body = csv_bytes(
        ["company", "title", "official_url", "application_url", "source_seen_at",
         "requisition_or_posting_id"],
        [COMPANY, TITLE, YC, source_url, "2026-01-02", "ab123"],
    )
    private_pack.import_pack(archive(tmp_path, [(private_pack.OPENINGS, body)]), db=db, commit=True)
    with tracker.session(db_path=db, write=True) as conn:
        job = JobPosting(source="ashby:acme", company=COMPANY, title=TITLE,
                         url=ASHBY, board_posting_id=UID)
        direct, _ = store.save_discovered_job(conn, job)
        app = tracker.add_discovered(conn, direct["id"])
    return db, app


@pytest.mark.parametrize("stage,applied,key", [
    ("Review", None, ""),
    ("Interview", "2026-01-12", ""),
    ("Interview", "2026-01-12", "roletrail:older-ledger:4"),
])
def test_cross_source_page_is_held_without_writes(tmp_path, provider, stage, applied, key):
    db, app = vacancy(tmp_path)
    page = provider.seed(stage=stage, posting=YC)
    props = provider.pages[page]["properties"]
    props.update(notion_properties({"Company": COMPANY, "Role": TITLE, "RoleTrail ID": key,
                                   "Applied": applied, "Follow-up": "2026-01-15"}))
    props["Owner notes"] = {"rich_text": [{"type": "text", "text": {"content": "Call on Friday"}}]}
    original = deepcopy(provider.pages)
    for _ in range(2):
        result = connections.sync_notion(db)
        assert provider.pages == original
        assert result["protected"] == 1
        assert result["reconciliation"][0]["application_id"] == app
    assert not [url for method, url, _ in provider.calls if method == "PATCH" or url.endswith("/pages")]
    with tracker.session(db_path=db) as conn:
        assert tracker.row(conn, app)["applied_at"] is None
        assert conn.execute("SELECT count(*) FROM notion_sync_items").fetchone()[0] == 0


def test_shared_posting_ids_do_not_retarget_manual_tracker(tmp_path):
    db = tmp_path / "tracker.db"
    shared = "https://example.org/shared-application"
    with tracker.session(db_path=db, write=True) as conn:
        manual = tracker.add_external(conn, COMPANY, TITLE, shared)
        jobs = [
            store.upsert_job(conn, JobPosting(source="ashby:acme", company=COMPANY, title=TITLE,
                             url=shared, board_posting_id=rid))[0]
            for rid in ("vacancy-a", "vacancy-b")
        ]
        apps = [tracker.add_discovered(conn, job_id) for job_id in jobs]
        assert len({manual, *apps}) == 3
        assert conn.execute("SELECT job_id FROM applications WHERE id=?", (manual,)).fetchone()[0] is None
        with pytest.raises(ValueError, match="multiple requisitions"):
            tracker.add_external(conn, COMPANY, TITLE, shared)
        assert apps == [tracker.add_discovered(conn, job_id) for job_id in jobs]


def test_notions_mixed_review_and_interview_on_one_exact_url_are_both_protected(tmp_path, provider):
    db, _ = vacancy(tmp_path)
    provider.seed(stage="Review", posting=ASHBY)
    provider.seed(stage="Interview", posting=ASHBY)
    original = deepcopy(provider.pages)
    result = connections.sync_notion(db)
    assert result["protected"] == 1
    assert provider.pages == original


def test_unverified_source_page_blocks_write_without_claiming_a_match(tmp_path, provider):
    db, _ = vacancy(tmp_path, source_url=f"https://jobs.ashbyhq.com/other/{UID}")
    page = provider.seed(posting=YC)
    provider.pages[page]["properties"].update(notion_properties({"Company": COMPANY, "Role": TITLE}))
    original = deepcopy(provider.pages)
    assert connections.sync_notion(db)["protected"] == 1
    assert provider.pages == original
    assert not [url for method, url, _ in provider.calls if method == "PATCH" or url.endswith("/pages")]


def test_preexisting_application_ids_are_held_before_any_create(tmp_path, provider):
    db, employer_app = vacancy(tmp_path)
    with tracker.session(db_path=db, write=True) as conn:
        # Simulate records created before cross-source identity was available.
        publisher_app = store.record_application(conn, company=COMPANY, role=TITLE)
        conn.execute("INSERT INTO tracker_details(app, posting) VALUES (?,?)", (publisher_app, YC))
    results = connections.sync_notion(db)
    assert results["protected"] == 2
    assert {r["application_id"] for r in results["reconciliation"]} == {employer_app, publisher_app}
    assert not provider.pages
    with tracker.session(db_path=db) as conn:
        assert [r["id"] for r in conn.execute("SELECT id FROM applications ORDER BY id")] == [
            employer_app, publisher_app,
        ]
        assert conn.execute("SELECT count(*) FROM notion_sync_items").fetchone()[0] == 0


def test_moved_keyed_page_keeps_id_and_prior_receipt(tmp_path, provider):
    db, _ = vacancy(tmp_path)
    assert connections.sync_notion(db)["created"] == 1
    page = next(iter(provider.pages.values()))
    with tracker.session(db_path=db) as conn:
        receipt = tuple(conn.execute("SELECT * FROM notion_sync_items").fetchone())
    page["properties"].update(notion_properties({"Posting": YC, "Stage": "Interview", "Applied": "2026-01-05"}))
    original = deepcopy(provider.pages)
    provider.calls.clear()
    for _ in range(2):
        assert connections.sync_notion(db)["protected"] == 1
    assert original == provider.pages
    assert not [url for method, url, _ in provider.calls if method == "PATCH" or url.endswith("/pages")]
    with tracker.session(db_path=db) as conn:
        assert tuple(conn.execute("SELECT * FROM notion_sync_items").fetchone()) == receipt
