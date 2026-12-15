"""Public job board feeds, isolated from live accounts, sites and scan receipts."""
import json
import os
from time import time

import pytest

from jobfinder import config, resource_feeds
from jobfinder.discover import portal_search as portals


@pytest.fixture(autouse=True)
def local_checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "hosted", lambda: False)


def _sources(**options):
    return {name: fetch for name, label, fetch in portals.feeds(**options) if label}


def test_reports_and_scheduler_list_sources_without_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(portals, "_read", lambda *_: pytest.fail("unexpected public lookup"))
    assert _sources() == _sources(due_only=True)
    assert {"jobsinblr", "remotive", "weworkremotely", "remoteok"} <= set(_sources())
    assert not (tmp_path / "private").exists()
    monkeypatch.setattr(config, "hosted", lambda: True)
    assert not portals.feeds() and not portals.feeds(due_only=True)


def test_remotive_throttle_survives_another_scan_without_replaying_cached_postings(monkeypatch):
    reads = []
    job = {"id": 42, "url": "https://remotive.com/remote-jobs/software-dev/ml-engineer-42",
           "company_name": "Example", "title": "ML Engineer", "candidate_required_location": "Worldwide",
           "description": "<p>Work with Python.</p>", "publication_date": "2026-11-17T12:20:10",
           "job_type": "full_time"}

    def read(url, deadline):
        reads.append(url)
        return json.dumps({"jobs": [job, job]})

    monkeypatch.setattr(portals, "_read", read)
    remotive = _sources(due_only=True)["remotive"]
    [posting] = remotive()
    assert posting.source == "remotive" and posting.board_posting_id == "42"
    assert posting.url == job["url"] and posting.posted_at == "2026-11-17"
    assert posting.employment_type == "full time" and posting.description == "Work with Python."
    assert set(_sources()) - set(_sources(due_only=True)) == {"remotive"}
    with pytest.raises(portals.BoardError, match="not due"):
        remotive()  # stale queue
    assert reads == ["https://remotive.com/api/remote-jobs"]
    assert portals._receipt().read_bytes() == b""
    old = time() - 6 * 3600 - 1
    os.utime(portals._receipt(), (old, old))
    assert _sources(due_only=True)["remotive"]() == [posting]
    assert len(reads) == 2


def test_failed_request_does_not_manufacture_last_success(monkeypatch):
    monkeypatch.setattr(portals, "_read", lambda *_: '{"error":"unavailable"}')
    with pytest.raises(portals.BoardError):
        portals.remotive()
    assert "remotive" in _sources(due_only=True)
    assert not portals._receipt().exists()


def test_local_scheduler_keeps_delayed_feed_in_health_only(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "jobfinder.db")
    assert not resource_feeds.portal_feeds()
    enabled = tmp_path / "private" / "company-review" / "enabled"
    enabled.parent.mkdir(parents=True)
    enabled.touch()
    monkeypatch.setattr(portals, "_read", lambda *_: '{"jobs":[]}')
    assert portals.remotive() == []
    all_ids = {key for key, _, _ in resource_feeds.feeds()}
    due = {key for key, _, _ in resource_feeds.due_feeds()}
    assert all_ids - due == {"remotive"}
    assert {"weworkremotely", "jobsinblr", "remoteok"} <= due


def _remoteok(place="Bengaluru", ident=53, **overrides):
    return dict({"id": str(ident), "date": "2026-12-14T10:20:30+00:00", "location": place,
                 "position": "Software Engineer", "company": "Acme", "description": "<p>Build APIs.</p>",
                 "url": f"https://remoteOK.com/remote-jobs/remote-software-engineer-acme-{ident}",
                 "apply_url": "https://different.example/track"}, **overrides)


def test_remoteok_dedupes_by_publisher_id_not_title_and_retains_original_link(monkeypatch):
    jobs = [{"legal": "Keep link"}, _remoteok(), _remoteok(), _remoteok(ident=54)]
    monkeypatch.setattr(portals, "_read", lambda *_: json.dumps(jobs))
    one, two = portals.remoteok()
    assert one.url == jobs[1]["url"] and one.location == "Remote - Bengaluru"
    assert one.source == "remoteok" and one.fingerprint != two.fingerprint
    assert not one.req_id and one.board_posting_id == "53"


@pytest.mark.parametrize("place", ["Indiana", "Asia", "Remote", "USA Only", "",
                                   "Worldwide except India", "Worldwide - selected countries"])
def test_ambiguous_or_unavailable_regions_are_not_indian_remote_roles(place, monkeypatch):
    jobs = [{"legal": "Keep link"}, _remoteok(place),
            _remoteok("Worldwide", 93, position="Software Engineer (US Only)"),
            _remoteok("Worldwide", 92, description="Must be based in Germany.")]
    monkeypatch.setattr(portals, "_read", lambda *_: json.dumps(jobs))
    assert portals.remoteok() == []


@pytest.mark.parametrize("bad_url", ["https://other.example/remote-jobs/job-54",
    "https://remoteok.com/remote-jobs/job%2f%2e%2e%2f-54",
    "https://remoteok.com/remote-jobs/job-543", "https://user@remoteok.com/remote-jobs/job-54",
    "https://remoteok.com/remote-jobs/job-54?redirect=evil", "https://remoteok.com/"])
def test_bad_remoteok_link_does_not_discard_valid_results(bad_url, monkeypatch):
    data = [{"legal": "Keep link"}, _remoteok(), _remoteok(ident=54, url=bad_url)]
    monkeypatch.setattr(portals, "_read", lambda *_: json.dumps(data))
    with pytest.raises(portals.SearchError) as failure:
        portals.remoteok()
    assert [item.board_posting_id for item in failure.value.postings] == ["53"]


def test_weworkremotely_keeps_attribution_and_handles_dates(monkeypatch):
    link = "https://weworkremotely.com/remote-jobs/example-backend-dev?utm_source=rss"
    item = f"""<item><title>Example: Developer: Backend</title><region>Anywhere in the World</region>
        <description><![CDATA[<p>Python</p><script>hidden</script>]]></description>
        <pubDate>Wed, 09 Dec 2026 15:54:32 +0000</pubDate>
        <expires_at>Wed, 09 Dec 2099 15:54:32 +0000</expires_at>
        <type>Full-Time</type><link>{link}</link></item>"""
    expired = item.replace("2099", "2021").replace("backend-dev", "expired")
    restricted = item.replace("<region>", "<state>California</state><region>")
    repeated = item.replace("utm_source=rss", "utm_source=other")
    xml = f"<rss><channel><title>Jobs</title>{expired}{restricted}{item}{repeated}</channel></rss>"
    monkeypatch.setattr(portals, "_read", lambda *_: xml)
    [job] = portals.weworkremotely()
    assert job.source == "weworkremotely" and job.company == "Example"
    assert job.title == "Developer: Backend" and job.description == "Python"
    assert job.employment_type == "Full-Time" and job.posted_at == "2026-12-09"
    assert job.url == link and job.source_expires_at > time()
    assert job.board_posting_id == link.split("?")[0]


@pytest.mark.parametrize("xml", ["<html>Hello</html>", "<rss/>", '<!DOCTYPE rss><rss/>'])
def test_invalid_and_unsafe_rss_are_not_reported_as_empty(monkeypatch, xml):
    monkeypatch.setattr(portals, "_read", lambda *_: xml)
    with pytest.raises(portals.BoardError):
        portals.weworkremotely()


_CARD = """<article><p>Acme</p><h3><a href="/job/78/api-engineer">API Engineer</a></h3>
         <li>1–3 yrs</li><li>Bengaluru</li><li>Hybrid</li><p>Build APIs.</p></article>"""


def _mock_blr(monkeypatch, pages, policy="User-agent: *\nAllow: /\nCrawl-delay: 3"):
    requests = []
    delays = []

    async def pause(seconds):
        delays.append(seconds)

    async def fetch(url, address, *, robots=False):
        assert address == "public-address"
        requests.append(url)
        if robots:
            return policy
        value = pages[url]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(portals.crawl_pages, "_resolve", lambda host: "public-address")
    monkeypatch.setattr(portals.crawl_pages, "_get", fetch)
    monkeypatch.setattr(portals.asyncio, "sleep", pause)
    return requests, delays


def test_blr_public_jobs_use_saved_page_parser_and_identity(monkeypatch):
    focused, latest = portals._BLR
    requests, delays = _mock_blr(monkeypatch, {
        focused: _CARD + _CARD.replace("/job/", "https://bad.example/job/"),
        latest: _CARD + _CARD.replace("/78/", "/79/").replace("Bengaluru", "₹2L a year"),
    })
    posting, other = portals.jobsinblr()
    assert requests == ["https://jobsinblr.in/robots.txt", "https://jobsinblr.in/software-engineer-jobs/?exp=1-3",
                        "https://jobsinblr.in/jobs/"]
    assert delays == [3, 3]
    assert posting.fingerprint == "jobsinblr:78" and posting.company == "Acme"
    assert other.fingerprint == "jobsinblr:79" and not other.location
    assert posting.url == "https://jobsinblr.in/job/78/api-engineer"
    assert posting.location == "Bengaluru" and posting.workplace_type == "Hybrid"
    assert posting.description.startswith("Experience: 1–3 yrs") and posting.description_is_summary


@pytest.mark.parametrize("broken_page", [0, 1])
def test_blr_keeps_results_from_other_page_on_partial_failure(monkeypatch, broken_page):
    pages = {url: _CARD for url in portals._BLR}
    pages[portals._BLR[broken_page]] = "<html>Unexpected page</html>"
    _mock_blr(monkeypatch, pages)
    with pytest.raises(portals.SearchError) as error:
        portals.jobsinblr()
    assert [job.fingerprint for job in error.value.postings] == ["jobsinblr:78"]


def test_blr_rechecks_robots_and_skips_prohibited_paths(monkeypatch):
    focused, latest = portals._BLR
    requests, delays = _mock_blr(monkeypatch, {latest: _CARD}, "User-agent: *\nDisallow: /software-")
    with pytest.raises(portals.SearchError) as error:
        portals.jobsinblr()
    assert requests == ["https://jobsinblr.in/robots.txt", latest] and delays == [1]
    assert len(error.value.postings) == 1


def test_blr_stops_after_rate_limit(monkeypatch):
    focused, latest = portals._BLR
    requests, _ = _mock_blr(monkeypatch, {focused: portals.watch.Limited("60")})
    with pytest.raises(portals.SearchError) as error:
        portals.jobsinblr()
    assert latest not in requests and not error.value.postings
