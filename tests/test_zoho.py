"""No unflagged Indium listing is usable without its matching public detail."""
from datetime import date, timedelta
from html import escape
import json

import pytest

from jobfinder.discover import base, crawl_pages, india_boards, zoho
from jobfinder.discover.ats_boards import BoardError
from jobfinder.discover.extra_boards import SearchError

ROOT = "https://indiumsoft.zohorecruit.com/jobs/Careers"
KEY = "668572000065924040"


def listing(**changes):
    return dict(id=KEY, Posting_Title="Senior Test Engineer",
                Job_Opening_Name="Senior Test Engineer", Country="India", City="Mumbai",
                Date_Opened=date.today().isoformat(), Job_Description="Test banking applications.",
                Job_Type="Permanent") | changes


def proof(url):
    return (f'<meta property="og:url" content="{url}">'
            '<meta name="twitter:title" content="Indium - Senior Test Engineer in Mumbai">'
            + r'<script>const data = "\x22id\x22:\x22' + KEY + r'\x22";</script>')


def test_indium_board_verifies_detail_on_same_pinned_host(monkeypatch):
    calls = []
    rows = [listing(), listing(), listing(id="668572000065924041", Is_Locked=True),
            listing(Publish=False), listing(Date_Opened=(date.today() - timedelta(days=181)).isoformat())]
    html = (f'<meta property="og:url" content="{ROOT}">'
            f'<input id="jobs" value="{escape(json.dumps(rows))}">')

    async def fetch(page, address):
        calls.append((page.url, address))
        return html if page.url == ROOT else proof(page.url)

    monkeypatch.setattr(india_boards.config, "hosted", lambda: False)
    monkeypatch.setattr(crawl_pages, "_resolve", lambda host: "pinned")
    monkeypatch.setattr(crawl_pages, "_fetch", fetch)
    role, = india_boards.zoho("indiumsoft", "Indium Software")
    assert role.url == f"{ROOT}/{KEY}/Senior-Test-Engineer?source=CareerSite"
    assert role.posted_at == date.today().isoformat() and role.location == "Mumbai, India"
    assert base.employer_url_id(role.url) == ("zoho:indiumsoft", KEY)
    assert calls == [(ROOT, "pinned"), (role.url, "pinned")]
    with pytest.raises(SearchError):
        india_boards.extract(html.replace("indiumsoft.", "example."), "example", "Example")


@pytest.mark.parametrize("change", [
    lambda text: text.replace("indiumsoft.", "other."),
    lambda text: text.replace(KEY, "668572000065924041"),
    lambda text: text.replace("Mumbai", "Delhi"),
    lambda text: text.split("<script>")[0],
    lambda text: text + "This job is closed",
])
def test_indium_rejects_missing_mismatched_or_closed_detail(change):
    with pytest.raises(SearchError) as exc:
        zoho.indium([listing()], "Indium Software", lambda url: change(proof(url)))
    assert exc.value.postings == []


def test_indium_rejects_malformed_ids_dates_and_events_before_network():
    def unexpected(url):
        pytest.fail("Untrusted row fetched")

    with pytest.raises(BoardError):
        zoho.indium([listing()], "Different employer", unexpected)
    with pytest.raises(SearchError):
        zoho.indium([listing(id="../bad"), listing(Date_Opened="yesterday")], "Indium", unexpected)
    assert not zoho.indium([listing(Posting_Title="CodeRush", Job_Opening_Name="CodeRush"),
                           listing(Publish=1), listing(Is_Locked="yes")], "Indium", unexpected)


def test_indium_limits_requests_and_preserves_verified_rows():
    calls = []
    rows = [listing(id=str(int(KEY) + i)) for i in range(3)]

    def detail(url):
        calls.append(url)
        return proof(url)

    with pytest.raises(SearchError) as err:
        zoho.indium(rows, "Indium Software", detail)
    assert len(calls) == 2 and len(err.value.postings) == 1
