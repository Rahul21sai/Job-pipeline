"""Offline fixtures for reviewed Avature RSS feeds. No external requests."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from jobfinder import watch
from jobfinder.discover import employer_rss as source

URL = "https://usijobs.deloitte.com/en_US/careersUSI/SearchJobs/feed/?jobRecordsPerPage=10&"
ARGS = (URL, "Deloitte", "deloitte-usi")
ORIGIN = "https://usijobs.deloitte.com"
LINK = ORIGIN + "/careersUSI/JobDetail/Junior-Analyst/12345"
DATE = "Mon, 19 May 2025 00:00:00 +0000"


def item(link=LINK, title="Junior Analyst", date=DATE):
    return (f"<item><title>{title}</title><link>{link}</link><guid>{link}</guid>"
            f"<pubDate>{date}</pubDate><description>1234</description></item>")


def rss(items):
    return ('<rss version="2.0"><channel><title>careersUSI</title>'
            f'<link>{ORIGIN}/en_US/careersUSI</link>{items}</channel></rss>')


def test_current_feed_keeps_real_dates_and_deduplicates_by_job_id():
    xml = rss(item() + item(link=LINK.replace("Junior-", "Senior-"), title="R&amp;D Analyst"))
    role, = source.extract(xml, *ARGS)
    assert role.url == ORIGIN + "/en_US/careersUSI/JobDetail/Senior-Analyst/12345"
    assert role.title == "R&D Analyst"
    assert role.board_posting_id == "12345"
    assert role.source == "static:deloitte-usi" and role.company == "Deloitte"
    assert role.posted_at == "2025-05-19"
    assert role.location == role.description == ""


@pytest.mark.parametrize("host,portal,company,slug", [
    ("jobs.slalom.com", "careersmarketplace", "Slalom Consulting", "slalom"),
    ("apply.deloitte.com", "careers", "Deloitte", "deloitte-us"),
])
def test_independent_employer_channels(host, portal, company, slug):
    url = f"https://{host}/en_US/{portal}/SearchJobs/feed/"
    if slug == "deloitte-us":
        url += "?jobRecordsPerPage=10&"
    xml = rss(item()).replace("usijobs.deloitte.com", host).replace("careersUSI", portal)
    assert source.supports(url)
    result, = source.extract(xml, url, company, slug)
    assert result.url == f"https://{host}/en_US/{portal}/JobDetail/Junior-Analyst/12345"
    assert result.company == company


@pytest.mark.parametrize("link", [
    LINK.replace("https:", "http:"), LINK.replace(".com", ".com.example.org"),
    LINK + "?tracking=1", LINK + "#fragment", LINK.replace("Junior", "../Elsewhere"),
    LINK.replace("careersUSI", "careers"), LINK.replace("12345", "index"),
])
def test_unrelated_links_are_dropped(link):
    result, = source.extract(rss(item() + item(link, title="Wrong")), *ARGS)
    assert result.title == "Junior Analyst"


@pytest.mark.parametrize("invalid", [
    "<!DOCTYPE rss>" + rss(item()), "<!ENTITY a 'bad'>" + rss(item()),
    "\0" + rss(item()), "<broken>", "x" * 256001, rss(item() * 301),
    rss(item()).replace("careersUSI", "other"), rss(item()).replace("<guid>", "<guid>X"),
    rss(item(date="not a date")), rss(item(date="Mon, 19 May 3025 00:00:00 +0000")),
])
def test_unsupported_feeds_fail_closed(invalid):
    with pytest.raises(watch.WatchError):
        source.extract(invalid, *ARGS)


def test_unapproved_employer_never_resolves(monkeypatch):
    monkeypatch.setattr(source.crawl_pages, "_resolve", lambda _: pytest.fail("network"))
    assert not source.supports(URL + "x")
    for args in ((URL + "x", *ARGS[1:]), (URL, "Other", ARGS[2]), (URL, ARGS[1], "other")):
        with pytest.raises(watch.WatchError):
            source.jobs(*args)


def run_fetch(monkeypatch, *, rules="", status=200, mime="text/xml", body=b"<rss/>"):
    pytest.importorskip("protego")
    ip = "192.0.2.5"
    robots = AsyncMock(return_value=rules)
    monkeypatch.setattr(source.crawl_pages, "_get", robots)
    client = source.httpx.AsyncClient

    async def handler(request):
        assert request.url.host == ip
        assert request.headers["Host"] == "usijobs.deloitte.com"
        assert request.extensions["sni_hostname"] == "usijobs.deloitte.com"
        assert "cookie" not in request.headers
        return source.httpx.Response(status, stream=source.httpx.ByteStream(body),
                                     headers={"Content-Type": mime, "Retry-After": "60"})

    def factory(**kwargs):
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        return client(transport=source.httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(source.httpx, "AsyncClient", factory)
    value = asyncio.run(source._read_feed(URL, ip))
    robots.assert_awaited_once_with(ORIGIN + "/robots.txt", ip, robots=True)
    return value


def test_transport_pins_feed_and_robots_to_same_address(monkeypatch):
    assert run_fetch(monkeypatch) == "<rss/>"


@pytest.mark.parametrize("options", [
    {"rules": "User-agent: *\nDisallow: /en_US/"}, {"rules": "User-agent: *\nCrawl-delay: 20"},
    {"status": 302}, {"mime": "text/html"}, {"body": b" " * 256001},
])
def test_unavailable_feeds_are_not_empty_results(monkeypatch, options):
    with pytest.raises(watch.WatchError):
        run_fetch(monkeypatch, **options)


def test_rate_limit_propagates_to_worker(monkeypatch):
    with pytest.raises(watch.Limited) as exc:
        run_fetch(monkeypatch, status=429)
    assert exc.value.retry_after == "60"
