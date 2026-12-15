"""Offline fixtures for the one-off evidence review and ongoing dashboard."""
import json

from jobfinder import config, coverage, resource_library
from jobfinder.discover import extra_registry
from tools import review_company_sources as links
from tools.reconcile_sources import reconcile
from tools.review_followups import followups


def test_public_job_links_exclude_lookalikes_and_application_ids():
    assert links.board("https://apply.workable.com/j/ABC123") == ""
    assert links.board("https://jobs.lever.co.example.org/tenant") == ""
    assert links.board("https://boards-api.greenhouse.io/anything/not-jobs/tenant") == ""
    assert links.board("https://boards.greenhouse.io/embed/job_board?for=example") == "greenhouse:example"
    assert links.board("https://example.wd5.myworkdayjobs.com/en-US/Public/job/123") == "workday:example:wd5:Public"
    assert links.board("https://example.keka.com/careers") == "keka:example"
    assert links.board("https://jobs.ashbyhq.com/our-board") == "ashby:our-board"
    assert not links._safe_url("https://example.com", "https://localhost/jobs")
    assert not links._safe_url("https://example.com", "/jobs?token=123")


def test_follow_explicit_same_employer_hiring_links_only():
    url = "https://example.org/"
    html = """
    <a href="https://jobs.example.org/current">Open positions</a>
    <a href="https://other.org/careers">Careers</a>
    <a href="https://jobs.lever.co/acme">Apply</a>
    <iframe src="https://jobs.ashbyhq.com/acme"></iframe>
    """
    found, pages = links.inspect_html(html, url)
    assert found == {"lever:acme": "link", "ashby:acme": "embed"}
    assert pages == ["https://jobs.example.org/current"]
    row = dict(seed=url, trail=[dict(url=url, state="Read", links=pages, boards={})])
    assert list(followups([row])) == [(url, pages[0])]
    row["trail"][0]["state"] = "Robots disallow this page."
    assert not list(followups([row]))


def test_no_board_enrollment_from_name_search_or_shared_link():
    url = "https://example.org/careers"
    rows = [dict(company=name, lead_url=url, alternate_urls="", review_flags="shared_link",
                 source_categories="careers_link") for name in ("Acme", "Acme India")]
    review = [dict(seed=url, checked_at="2026-12-15", trail=[
        dict(state="Read", boards={"lever:acme": "link"})])]
    targets = [dict(id="lever:acme", company="Acme", state="jobs", jobs=6, india=2,
                    checked_at="2026-12-15"),
               dict(id="greenhouse:acmeindia", company="Acme India", state="unsupported")]
    public = [dict(slug="acmeindia", status="listings", provider="ashby")]
    matched, other = reconcile(rows, review, targets, public)
    assert matched["targets"] == ["lever:acme"] and matched["india"] == 2
    assert other["state"] == "Review identity" and not other["targets"]
    assert other["directory_candidates"] == ["ashby:acmeindia"]


def test_company_directory_follows_current_board_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "jobfinder.db")
    path = tmp_path / "private" / "company-review" / "companies.jsonl"
    path.parent.mkdir(parents=True)
    rec = dict(company="Acme", url="https://acme.org", state="Connected", checked_at="2026-12-15",
               note="Old result", targets=["ashby:acme"])
    path.write_text("{bad\n" + json.dumps(rec), encoding="utf8")
    target = dict(id="ashby:acme", state="jobs", jobs=7, india=5)
    monkeypatch.setattr(coverage, "status", lambda: {"targets": [target]})
    key = rec["company"], rec["url"]
    assert "7 jobs, 5 in India" in resource_library._reviews()[key]["note"]
    target.update(state="failed", jobs=0, india=0)
    assert "Check failed" in resource_library._reviews()[key]["note"]
    target.update(state="jobs", jobs=1, india=1)
    assert "1 job, 1 in India" in resource_library._reviews()[key]["note"]
    target.update(state="unsupported")
    assert resource_library._reviews()[key]["state"] == "Needs review"


def test_hcm_site_must_be_explicit_and_workday_cannot_inject_path():
    record = dict(provider="oracle", company="Example", slug="acme",
                  evidence="https://example.org/careers", site="CX_1001")
    assert extra_registry._board(record).site == "CX_1001"
    assert extra_registry._board(dict(record, site="guess")) is None
    assert extra_registry._board(dict(record, slug="acme.example.net")) is None
    record.update(provider="workday", site="External", shard="wd5")
    assert extra_registry._board(dict(record, additional_sites=["../evil"])) is None
    board = extra_registry._board(dict(record, additional_sites=["External", "Students", "Students"]))
    assert board.additional_sites == ("Students",)


def test_local_catalog_refresh_shares_only_in_flight_work(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from jobfinder import catalog

    entered, joined, finish = Event(), Event(), Event()
    calls = []

    class Pending(catalog.Future):
        def result(self, *args, **kwargs):
            joined.set()
            return super().result(*args, **kwargs)

    monkeypatch.setattr(catalog, "Future", Pending)
    monkeypatch.setattr(config, "hosted", lambda: False)

    @catalog._one_local_catalog_read
    def load(view):
        calls.append(view)
        entered.set()
        assert finish.wait(10)
        return len(calls)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(load, view="all")
        assert entered.wait(5)
        second = pool.submit(load, view="all")
        try:
            assert joined.wait(5)
        finally:
            finish.set()
        assert first.result() == second.result() == 1
    assert load(view="all") == 2
