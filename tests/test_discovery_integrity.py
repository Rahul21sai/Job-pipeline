"""Read synthetic provider responses and write only isolated SQLite fixtures."""
from dataclasses import replace

import pytest

from jobfinder import store
from jobfinder.discover import additional_portals, extra_boards, portal_search
from jobfinder.discover.base import JobPosting, dedupe, posting_url_alias


@pytest.mark.parametrize("suffix", ["", "/application"])
def test_encoded_ashby_tenant_matches_verified_source(suffix):
    uuid = "a845522a-bc69-4120-893c-e3b99e4dc85a"
    url = f"https://jobs.ashbyhq.com/Test%20Employer/{uuid}"
    original = JobPosting("ashby:Test Employer", "Test Employer", "Engineer",
                          url=url, board_posting_id=uuid)
    echo = replace(original, source="rss", url=url + suffix, board_posting_id="")
    assert posting_url_alias(echo.url) == original.fingerprint == echo.fingerprint
    assert dedupe([echo, original]) == [original]
    assert posting_url_alias(url.replace("%20", "%2F")) != original.fingerprint


@pytest.mark.parametrize("url", [
    "https://job-boards.greenhouse.io/example/jobs/44",
    "https://jobs.ashbyhq.com/example/44",
    "https://jobs.lever.co/example/44",
    "https://www.amazon.jobs/en/jobs/44/engineer",
])
def test_earlyapply_matches_explicit_id_to_ats_destination(url):
    assert additional_portals._job_url(url, "44") == url
    assert not additional_portals._job_url(url, "45")
    assert not additional_portals._job_url(url + "?gh_jid=45", "45")


@pytest.mark.parametrize("kind", ["publisher", "board"])
def test_conflicting_ids_are_withheld_even_if_repeated(kind):
    first = JobPosting("remoteok", "Employer", "Developer", board_posting_id="42",
                       url="https://remoteok.com/remote-jobs/42")
    different = replace(first, title="Designer")
    good = replace(first, board_posting_id="43", url="https://remoteok.com/remote-jobs/43")
    records = [first, good, different, first]
    with pytest.raises(extra_boards.SearchError) as failure:
        if kind == "publisher":
            portal_search._current(records, lambda item: item)
        else:
            extra_boards._results(records, len(records))
    assert failure.value.postings == [good]


def test_catalog_keeps_employer_source_and_expiry_during_replays(tmp_path):
    original = JobPosting("greenhouse:acme", "Acme", "Developer",
                          url="https://job-boards.greenhouse.io/acme/jobs/123",
                          board_posting_id="123", source_expires_at=1)
    echo = replace(original, source="rss:feed", company="Publisher", title="Syndicated",
                   url=original.url + "?utm_campaign=copy", source_expires_at=None)
    with store.session(tmp_path / "check.db") as conn:
        def save(posting):
            store.save_market_catalog(conn, [posting], personal_fingerprints=set())
            return conn.execute("SELECT * FROM market_catalog").fetchone()
        save(original)
        assert save(replace(original, source_expires_at=None))["source_expires_at"] == 1
        conn.execute("UPDATE market_catalog SET delisted_at='2026-12-10'")
        record = save(echo)
        assert record["source"] == original.source and record["url"] == original.url
        assert record["delisted_at"] == "2026-12-10"
        assert conn.execute("SELECT COUNT(*) FROM vacancy_source_history").fetchone()[0] == 2
        refreshed = save(replace(original, source_expires_at=2_000_000_000))
        assert refreshed["source_expires_at"] == 2_000_000_000 and not refreshed["delisted_at"]


def test_lever_application_and_listing_share_one_verified_id():
    listing = "https://jobs.lever.co/example/414540ee-09af-4620-92ef-20f87af5cf41"
    assert posting_url_alias(listing + "/apply") == posting_url_alias(listing)
    assert not posting_url_alias("https://jobs.lever.co/example/apply")
    assert not posting_url_alias("https://example.com/jobs/42/apply")


@pytest.mark.parametrize("second_total", [1, 3])
def test_smartrecruiters_changing_totals_are_partial(monkeypatch, second_total):
    def vacancy(n):
        return {"id": str(n), "name": "Developer", "company": {"identifier": "example"},
                "postingUrl": f"https://jobs.smartrecruiters.com/example/{n}-developer"}

    pages = iter([{"content": [vacancy(1)], "totalFound": 2},
                  {"content": [vacancy(n) for n in range(2, second_total + 1)], "totalFound": second_total}])
    monkeypatch.setattr(extra_boards, "_json", lambda *_: next(pages))
    monkeypatch.setattr(extra_boards, "_smart_prior", lambda *_: {})
    monkeypatch.setattr(extra_boards.time, "sleep", lambda *_: None)
    with pytest.raises(extra_boards.SearchError) as error:
        extra_boards.smartrecruiters("example", "Example")
    assert [job.board_posting_id for job in error.value.postings] == ["1"]
