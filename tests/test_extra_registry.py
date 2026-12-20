"""Exercise explicit additional sources in the hourly and selected discovery paths."""
import json
import sqlite3

import pytest

from jobfinder import collection, config, coverage, source_status
from jobfinder.discover import (JobPosting, ats_boards, base, extra_boards, extra_registry,
                                static_jobs, workday)


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch, unconfigured_discovery):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "HIMALAYAS_ENABLED", False)
    (config.DATA_DIR / "targets").mkdir(parents=True)


def configure(*entries):
    path = config.DATA_DIR / "targets/extra_boards.json"
    path.write_text(json.dumps(entries), encoding="utf8")


def board(provider, slug, **fields):
    return dict(provider=provider, slug=slug, company="Example", evidence="https://example.org/careers") | fields


def test_registry_excludes_guesswork_duplicates_and_untrusted_paths(monkeypatch):
    monkeypatch.setattr(config, "ASHBY_BOARDS", ["Demo"])
    monkeypatch.setattr(workday, "SEEDS", [("acme", "wd5", "External", "Acme")])
    configure(board("ashby", "demo"), board("workday", "Acme", shard="wd12", site="Site"),
              board("lever", "a/../other"), board("workday", "test", shard="wd2.bad", site="Main"),
              board("recruitee", "new", evidence=""), board("unexpected", "new"),
              board("static", "bad", url="https://name:pass@example.org/jobs"),
              board("workable", "Case_Sensitive"), board("workable", "case_sensitive"))
    assert [b.key for b in extra_registry.load()] == ["workable:Case_Sensitive"]
    monkeypatch.setenv("JF_HOSTED", "1")
    assert extra_registry.load() == []


def test_shared_workday_tenant_preserves_separate_employers(monkeypatch):
    from dataclasses import replace
    from jobfinder import discover, universal_search

    first = board("workday", "priceline", shard="wd1", site="Priceline", company="Priceline",
                  india_wide=True)
    second = board("workday", "priceline", shard="wd1", site="BookingHoldings",
                   company="Booking Holdings", include_global=True)
    configure(first, second, dict(second))
    original = "workday:priceline"
    holding = "workday:priceline.bookingholdings"
    assert [b.key for b in extra_registry.load()] == [original, holding]

    def response(url, _body):
        assert url in {"https://priceline.wd1.myworkdayjobs.com/wday/cxs/priceline/Priceline/jobs",
                       "https://priceline.wd1.myworkdayjobs.com/wday/cxs/priceline/BookingHoldings/jobs"}
        return json.dumps({"total": 1, "jobPostings": [{
            "title": "Developer", "externalPath": "/job/IN/Developer_R100", "bulletFields": ["R100"],
            "locationsText": "Bengaluru, India"}]})

    monkeypatch.setattr(workday, "_post", response)
    tasks = dict(discover.employer_tasks(None, config, []))
    assert original + ":global" not in tasks and holding + ":India" not in tasks
    direct, = tasks[original + ":India"]()
    parent, = tasks[holding + ":global"]()
    assert (direct.company, direct.source) == ("Priceline", original)
    assert (parent.company, parent.source) == ("Booking Holdings", holding)
    assert coverage._target(holding + ":Bengaluru") == holding
    assert coverage._employers(tasks.items())[holding] == parent.company
    assert universal_search._board_urls()[holding] == "https://priceline.wd1.myworkdayjobs.com/BookingHoldings"
    assert workday.detail_url(parent).endswith("/wday/cxs/priceline/BookingHoldings/job/IN/Developer_R100")
    assert workday.detail_url(direct).endswith("/wday/cxs/priceline/Priceline/job/IN/Developer_R100")
    assert not workday.detail_url(replace(parent, url=direct.url))
    assert not workday.detail_url(replace(parent, source=original))
    assert not workday.detail_url(replace(parent, url=parent.url.replace("wd1", "wd3")))


def test_shared_workday_tenant_rejects_cross_site_labels(monkeypatch):
    second = board("workday", "priceline", shard="wd1", site="BookingHoldings",
                   company="Booking Holdings")
    configure(dict(second, additional_sites=["Priceline"]), dict(second, shard="wd5"),
              dict(second, company="Priceline"), dict(second, site="Anything"),
              dict(second, slug="Priceline"))
    assert extra_registry.load() == []
    monkeypatch.setattr(workday, "_post", lambda *_: pytest.fail("Unreviewed site requested"))
    with pytest.raises(workday.BoardError):
        workday.jobs("priceline", "wd1", "BookingHoldings", "Priceline")


def job(provider, slug, company, code="123"):
    return JobPosting(f"{provider}:{slug}", company, "Software Engineer", "Bengaluru",
                      f"https://example.org/{provider}/{slug}/{code}", board_posting_id=code)


def test_regional_oracle_sites_share_host_with_board_search(monkeypatch):
    from jobfinder import universal_search
    from jobfinder.discover import oracle_hcm

    configure(board("oracle", "original", site="CX_1"))
    path = config.DATA_DIR / "targets/regional_boards.json"
    path.write_text(json.dumps([board("oracle", "east", site="CX_3", region="ap2"),
                                board("oracle", "west", site="CX_1", region="ap2.other"),
                                board("oracle", "bad", site="CX_1", region=None)]), encoding="utf8")
    monkeypatch.setattr(oracle_hcm, "jobs", lambda host, site, *_args, **_kw: (host, site))
    assert [b.fetch() for b in extra_registry.load()] == [
        ("original.fa.ocs.oraclecloud.com", "CX_1"), ("east.fa.ap2.oraclecloud.com", "CX_3")]
    assert universal_search._board_urls()["oracle:east"] == (
        "https://east.fa.ap2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_3/jobs")


@pytest.mark.parametrize("partial", [False, True])
def test_workday_india_filters_regular_and_partial_results(monkeypatch, partial):
    from jobfinder import discover

    configure(board("workday", "one", shard="wd1", site="Jobs", india_wide=True),
              board("workday", "two", shard="wd1", site="Jobs", india_wide="false", include_global=True))

    def fake(tenant, shard, site, company, place, *, configured_board):
        assert (tenant, shard, site, place, configured_board) == ("one", "wd1", "Jobs", "India", True)
        rows = [JobPosting("workday:one", company, "Developer", city, f"https://example.org/{i}")
                for i, city in enumerate(("Mumbai", "Indiana - Indianapolis", "Remote, India", "US"))]
        if partial:
            raise workday.SearchError(RuntimeError("Page failed"), rows)
        return rows

    monkeypatch.setattr(workday, "jobs", fake)
    tasks = dict(discover.employer_tasks(None, config, []))
    assert "workday:one:Bengaluru" in tasks
    assert "workday:two:India" not in tasks
    assert "workday:two:global" in tasks and "workday:one:global" not in tasks
    monkeypatch.setattr(workday, "jobs", lambda *args, **kw: (args, kw))
    assert tasks["workday:two:global"]() == (("two", "wd1", "Jobs", "Example", ""), {"configured_board": True})
    monkeypatch.setattr(workday, "jobs", fake)
    fetch = tasks["workday:one:India"]
    if partial:
        with pytest.raises(workday.SearchError) as error:
            fetch()
        rows = error.value.postings
    else:
        rows = fetch()
    assert [row.location for row in rows] == ["Mumbai", "Remote, India"]


def test_zoho_india_links_are_distinct_from_other_tenants_and_regions():
    from tools.review_company_sources import board
    from jobfinder import market
    link = "https://example.zohorecruit.in/jobs/Careers/14523/Engineer?source=CareerSite"
    assert "zoho-in" in market._OFFICIAL and board(link) == "zoho-in:example"
    identity = base.employer_identity("zoho-in:example", "", "14523")
    assert identity and identity == base.employer_identity("", link)
    assert identity == base.employer_identity("", link.replace("Careers", "careers"))
    for other in (link.replace(".in/", ".com/"), link.replace("example.", "other."),
                  link.replace(".in/", ".in.invalid/"), link.replace("14523", "123")):
        assert identity != base.employer_identity("", other)


def test_zycus_requires_employer_job_card_and_correct_tenant():
    page = "https://www.zycus.com/company/careers/india-careers"
    link = "https://zycus.talismatic.com/jobs/J12345678"
    html = (f'<li class="jobbox-item"><h3><a href="{link}">AI Engineer</a></h3>'
            '<ul><li class="jobbox-location"><span>Location:</span> Bangalore</li></ul></li>')
    [job] = static_jobs.extract(html, page, "Zycus", "zycus-india")
    assert (job.title, job.url, job.location) == ("AI Engineer", link, "Bangalore")
    for bad in (html.replace("zycus.", "other."), html.replace("jobbox-item", "article"),
                html.replace("J12345678", "apply")):
        assert not static_jobs.extract(bad, page, "Zycus", "zycus-india")
    assert not static_jobs.extract(html, page, "Unrelated", "zycus-india")


def test_itransition_scopes_cities_to_the_correct_vacancy():
    page = "https://www.itransition.com/careers/vacancies"
    html = ('<a class="vacancy-link" href="/careers/developer"><h5 class="vacancy-link-title">'
            'Java Developer</h5><span class="vacancy-tag-city">Warsaw</span>'
            '<span class="vacancy-tag-city">London</span></a>'
            '<a href="/careers/training">Training</a>'
            '<a class="vacancy-link" href="/careers/engineer">'
            '<h5 class="vacancy-link-title">Data Engineer</h5></a>')
    first, second = static_jobs.extract(html, page, "Itransition", "itransition")
    assert first.title == "Java Developer" and first.location == "Warsaw; London"
    assert second.title == "Data Engineer" and not second.location
    assert not static_jobs.extract(html, page, "Other", "itransition")


def test_only_reviewed_block_links_are_upgraded():
    def payload(url):
        return {"jobs": [{"id": 1, "absolute_url": "http://block.xyz/careers/jobs/123?gh_jid=123"},
                         {"id": 2, "absolute_url": "http://block.xyz.example.org/careers/jobs/123"}]}

    assert [j.url for j in ats_boards.greenhouse("block", "Block", get_json=payload)] == [
        "https://block.xyz/careers/jobs/123?gh_jid=123", "http://block.xyz.example.org/careers/jobs/123"]
    assert ats_boards.greenhouse("other", "Other", get_json=payload)[0].url.startswith("http://")


@pytest.mark.parametrize("board,original,expected", [
    ("circleci", "http://www.circleci.com/careers/jobs/123/?gh_jid=123",
     "https://circleci.com/careers/jobs/123/?gh_jid=123"),
    ("squarespace", "http://www.squarespace.com/about/careers?gh_jid=123",
     "https://job-boards.greenhouse.io/embed/job_app?for=squarespace&token=123"),
])
def test_greenhouse_upgrade_requires_exact_host_tenant_and_id(board, original, expected):
    job = {"id": 123, "absolute_url": original}
    assert ats_boards._greenhouse_link(board, job) == expected
    assert ats_boards._greenhouse_link("other", job) == original
    assert ats_boards._greenhouse_link(board, dict(job, id=12)) == original
    for url in (original.replace(".com/", ".com.invalid/"), original + "&next=other", expected):
        assert ats_boards._greenhouse_link(board, dict(job, absolute_url=url)) == url


def test_employer_index_respects_latest_individual_detail_result(tmp_path):
    from types import SimpleNamespace
    cards = [SimpleNamespace(url=f"https://example.org/jobs/{n}") for n in range(4)]
    checks = [(0, "Read"), (0, "Gone"), (1, "Gone"), (1, "Read"), (2, "Restricted")]
    (tmp_path / "detail-log.jsonl").write_text("\n".join(
        json.dumps({"url": cards[i].url, "state": state}) for i, state in checks))
    assert static_jobs._check_details(cards, tmp_path) == [cards[1], cards[3]]


def test_hackerearth_detail_links_are_scoped_to_the_reviewed_host():
    html = ('<a href="/apply/jobs/details/AaYbkktepJ?&">Application Engineer</a>'
            '<a href="/apply/jobs/">Other roles</a>'
            '<a href="/apply/jobs/details/short">Developer</a>')
    for host in ("hackerearth.applytojob.com", "other.applytojob.com"):
        url = f"https://{host}/apply/jobs/"
        roles = static_jobs.extract(html, url, "HackerEarth", "hackerearth")
        assert [r.title for r in roles] == (["Application Engineer"] if host.startswith("hackerearth.") else [])


def test_hourly_inventory_and_ingestion_share_verified_sources(monkeypatch):
    configure(board("workday", "north", shard="wd3", site="Career_Site"),
              board("greenhouse", "fancy", company="Display Name"),
              board("static", "city", url="https://example.org/jobs"),
              *(board(provider, "acme") for provider in extra_boards.PLATFORMS))
    calls = []

    def workday_jobs(tenant, shard, site, company, place, *, configured_board):
        calls.append((tenant, shard, site, configured_board))
        return [job("workday", tenant, company)]

    def adapter(kind):
        def fetch(slug, company):
            if kind == "smartrecruiters":
                raise extra_boards.SearchError(ValueError("HTTP 429"), [job(kind, slug, company)])
            return [job(kind, slug, company)]
        return fetch

    monkeypatch.setattr(workday, "jobs", workday_jobs)
    monkeypatch.setattr(ats_boards, "greenhouse", adapter("greenhouse"))
    monkeypatch.setattr(extra_boards, "adapter", adapter)
    monkeypatch.setattr(static_jobs, "jobs", lambda url, name, slug: [job("static", slug, name)])
    expected = 3 + len(extra_boards.PLATFORMS)
    assert source_status.employer_count() == len(coverage.status()["targets"]) == expected + 4
    assert not config.DB_PATH.exists()
    result = collection.collect("boards", "", "")
    assert result.state == "partial" and result.added == result.received == expected
    assert calls and set(calls) == {("north", "wd3", "Career_Site", True)}
    report = coverage.status()
    assert report["ingested"] and report["unique"] == expected
    rows = {r["id"]: r for r in report["targets"]}
    assert rows["greenhouse:fancy"]["company"] == "Display Name"
    assert rows["workday:north"]["jobs"] == rows["static:city"]["india"] == 1
    assert rows["smartrecruiters:acme"]["state"] == "partial"
    assert rows["smartrecruiters:acme"]["jobs"] == 1
    assert coverage.main(["--target", "workable:acme"]) == 0
    with sqlite3.connect(config.DB_PATH) as conn:
        assert conn.execute("SELECT count(*) FROM jobs WHERE eligibility IS NOT NULL").fetchone() == (expected,)
        assert conn.execute("SELECT count(*) FROM market_catalog").fetchone() == (expected,)


def test_failed_hourly_ingestion_never_advertises_a_fresh_scan(monkeypatch):
    from jobfinder import store
    configure(board("lever", "retry"))
    monkeypatch.setattr(ats_boards, "lever", lambda slug, name: [job("lever", slug, name)])
    coverage._publish({"finished_at": "older"})

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(store, "save_discovered_job", fail)
    with pytest.raises(sqlite3.OperationalError):
        collection.collect("boards", "", "")
    assert coverage.status()["finished_at"] == "older"
    assert not coverage.running()


@pytest.mark.parametrize("provider,url", [
    ("workable", "https://apply.workable.com/Example/j/123/"),
    ("smartrecruiters", "https://jobs.smartrecruiters.com/Example/123-engineer"),
])
def test_partner_alias_cannot_replace_direct_record(provider, url):
    listing = job(provider, "Example", "Example")
    listing.url = url
    copy = job("static", "external", "Example", "secondary")
    copy.url, copy.description = url, "Longer details"
    assert listing.fingerprint.startswith("board:")
    assert listing.fingerprint == copy.fingerprint
    assert base.dedupe([copy, listing]) == [listing]
    assert listing.fingerprint != job(provider, "Other", "Example").fingerprint
    assert listing.fingerprint != job(provider, "Example", "Example", "124").fingerprint
    assert not base.employer_identity("", "https://apply.workable.com/j/123/")
