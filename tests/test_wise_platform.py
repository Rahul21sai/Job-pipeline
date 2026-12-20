"""Verify that the dedicated Wise tenant never turns into a general Wise feed."""
import pytest

from jobfinder.discover import extra_boards as boards
from jobfinder.discover.extra_registry import Board


WISE = Board("smartrecruiters", "Wise", "Wise Platform")
BASE = "https://api.smartrecruiters.com/v1/companies/Wise/postings"


def listing(code="123", **changes):
    return {
        "id": code, "company": {"identifier": "Wise", "name": "Wise"},
        "name": "Software Engineer - WISE Platform", "location": {"city": "London"},
        "releasedDate": "2026-12-10T00:00:00Z",
        "postingUrl": f"https://jobs.smartrecruiters.com/Wise/{code}-engineer",
        **changes,
    }


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(boards, "_json", lambda *_: pytest.fail("Unexpected public read"))
    monkeypatch.setattr(boards, "_smart_prior", lambda *_: {})
    monkeypatch.setattr(boards.time, "sleep", lambda *_: None)
    monkeypatch.setattr(boards.time, "time", lambda: boards.timestamp("2026-12-20T00:00:00Z"))


def test_platform_filters_before_details_and_pages_over_the_full_result_count(monkeypatch):
    rows = [listing(), listing("124", name="Other Platform", description="Wise Platform"),
            listing("125", name="Otherwise Platform"), listing("126", name="Wise Platforms"),
            listing("127", name="Wise Platform Enterprise Specialist")]
    calls = []

    def read(url, _deadline):
        calls.append(url)
        if url.endswith("offset=0"):
            return dict(content=rows[:4], totalFound=5)
        if url.endswith("offset=4"):
            return dict(content=rows[4:], totalFound=5, offset=4)
        return next(row for row in rows if url.endswith("/" + row["id"]))

    monkeypatch.setattr(boards, "_json", read)
    first, second = WISE.fetch()
    assert calls == [BASE + "?q=Platform&limit=100&offset=0", BASE + "/123",
                     BASE + "?q=Platform&limit=100&offset=4", BASE + "/127"]
    assert first.source == "smartrecruiters:Wise" and first.company == "Wise Platform"
    assert first.url == rows[0]["postingUrl"] and second.board_posting_id == "127"


@pytest.mark.parametrize("changes", [
    {"company": {"name": "Wise", "identifier": "Other"}},
    {"company": {"name": "Other", "identifier": "Wise"}},
    {"releasedDate": "2026-09-20T00:00:00Z"},
    {"releasedDate": "2026-12-30T00:00:00Z"},
    {"releasedDate": "not a date"}, {"name": "Payments Platform"},
])
def test_exclude_wrong_employer_or_out_of_window_on_list_and_detail(monkeypatch, changes):
    data = iter([dict(content=[listing(**changes)], totalFound=1),
                 dict(content=[listing()], totalFound=1), listing(**changes)])
    monkeypatch.setattr(boards, "_json", lambda *_: next(data))
    assert WISE.fetch() == []
    assert WISE.fetch() == []


def test_details_bounded_with_existing_approved_matches_reused(monkeypatch):
    jobs = [listing(), listing("124")]
    calls = []

    def read(url, _deadline):
        if "?" in url:
            return dict(content=jobs, totalFound=2)
        calls.append(url)
        return listing(url.rsplit("/", 1)[1])

    monkeypatch.setattr(boards, "MAX_DETAILS", 1)
    monkeypatch.setattr(boards, "_json", read)
    with pytest.raises(boards.DetailLimit) as exc:
        WISE.fetch()
    job, = exc.value.postings
    monkeypatch.setattr(boards, "_smart_prior", lambda *_: {"123": (job.url, "prior", True)})
    assert [job.board_posting_id for job in WISE.fetch()] == ["123", "124"]
    assert calls == [BASE + "/123", BASE + "/124"]


def test_page_limit_and_protection_from_unscoped_sources(monkeypatch):
    for slug, name in [("Wise", "Wise"), ("wise", "Wise Platform"), ("Other", "Wise Platform")]:
        with pytest.raises(boards.BoardError):
            boards.smartrecruiters(slug, name)
    monkeypatch.setattr(boards, "MAX_PAGES", 1)
    monkeypatch.setattr(boards, "_json", lambda *_: dict(content=[listing(name="Payments")], totalFound=2))
    with pytest.raises(boards.DetailLimit):
        WISE.fetch()
