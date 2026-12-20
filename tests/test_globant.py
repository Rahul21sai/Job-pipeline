"""Synthetic public job pages based on Globant's visible and serialized fields."""
import json

import pytest

from jobfinder import watch
from jobfinder.discover import globant as source
from jobfinder.discover.globant import extract

ROOT = "https://career.globant.com/job/"
URL = ROOT + "SAPABAPFioriDeveloperTech/79289"
TITLE = "SAP ABAP Fiori Developer Tech"
LOCATION = "Maharashtra, India"


def page(*, slug="SAPABAPFioriDeveloperTech", route_id="79289", **changes):
    job = dict(jobReqId="79289", jobTitle=TITLE, jobDescription="$46", location=LOCATION,
               status="Approved", country="India", createdDateTime="2026-12-07T06:48:45.000Z")
    model = json.dumps({"c": ["", "job", slug, route_id], "data": job | changes},
                       ensure_ascii=False, separators=(",", ":"))
    split = model.index("jobReqId") + 3
    scripts = "".join('<script>self.__next_f.push(' + json.dumps([1, chunk]) + ')</script>'
                      for chunk in (model[:split], model[split:]))
    return f"""<html><head><meta property="og:title" content="Join now | Globant Careers">
      <link rel="canonical" href="https://career.globant.com/"><title>{TITLE}</title></head>
      <body><article><div><h3>{TITLE}</h3><div><button class="disabled:bg-primary">Apply</button></div></div>
      <span class="flex bodySm"><svg><path/></svg><!-- -->{LOCATION}</span>
      <button id="share-button">Share</button>
      <div class="html-format"><p>At Globant we work with international teams to build
      responsive enterprise applications.</p><p>Strong experience in ABAP is required.</p></div>
      </article><h3>Globant careers FAQ</h3>{scripts}</body></html>"""


def test_matching_article_and_server_record_produce_one_stable_role():
    job = extract(page(), URL)
    assert (job.company, job.source, job.url) == ("Globant", "static:globant", URL)
    assert (job.title, job.location) == (TITLE, LOCATION)
    assert job.board_posting_id == job.requisition_id == job.req_id == "79289"
    assert "Strong experience" in job.description and "FAQ" not in job.description
    assert not job.posted_at
    assert extract(page().replace("</body>", "<button>Apply</button></body>"), URL) == job
    alternate = extract(page(slug="SAPPerú"), ROOT + "SAPPer%C3%BA/79289")
    assert alternate.fingerprint == job.fingerprint
    second = extract(page(route_id="79290", jobReqId="79290"), URL[:-2] + "90")
    assert second.fingerprint != job.fingerprint


@pytest.mark.parametrize("changes", [
    {"route_id": "71335"}, {"slug": "OtherRole"}, {"jobReqId": "79330"}, {"jobReqId": 79289},
    {"jobTitle": "Another job"}, {"location": "Lima, Peru"}, {"status": "Closed"},
    {"status": None}, {"status": "Draft"},
])
def test_reject_stale_or_conflicting_job_metadata(changes):
    assert extract(page(**changes), URL) is None


@pytest.mark.parametrize("before,after", [
    ("| Globant Careers", "| Another employer"), ("<article>", "<article hidden>"),
    ('<button class=', '<button disabled class='), ("Apply</button>", "Share</button>"),
    ("<div><button", '<div aria-hidden="true"><button'),
    ("<span class=", '<span style="display:none" class='),
    ("<h3>", "<h3>Another job</h3><h3>"), ("<title>", "<title>Wrong "),
    ("</article>", "This position has been filled.</article>"),
    ("<article>", "<template><article>"), ('class="html-format"', 'class="footer"'),
    ("</article>", "This posting has expired.</article>"), ("<script>", "<script src='other'>"),
    ("self.__next_f.push(", "self.__next_f.push(invalid"),
])
def test_requires_active_visible_article_and_valid_embedded_payload(before, after):
    assert extract(page().replace(before, after), URL) is None


@pytest.mark.parametrize("url", [
    URL + "?redirect=1", URL + "#apply", URL + "/", URL.replace("https", "http"),
    URL.replace("globant.com", "globant.com.example"), ROOT + "%2Fother/79289",
    ROOT + "SAPABAPFioriDeveloperTech/0", "",
])
def test_rejects_noncanonical_routes(url):
    assert extract(page(), url) is None


def sitemap(*links):
    rows = "".join(f"<url><loc>{link}</loc></url>" for link in links)
    return f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{rows}</urlset>'


def test_sitemap_limits_detail_links_to_validated_requisitions():
    good = ROOT + "SAPPerú/79290"
    assert source._links(sitemap(
        URL, URL, good, good.replace("ú", "%C3%BA"), URL + "?x=1", URL + "/",
        URL.replace("globant.com", "globant.com.example"), ROOT + "Foo%2Fbar/79291",
        URL.replace("https:", "http:"), ROOT + "Foo%252fbar/79292", ROOT + "not-a-job",
    )) == [good.replace("ú", "%C3%BA"), URL]


@pytest.mark.parametrize("bad", [
    sitemap(), "<sitemapindex/>", "<broken", "<!DOCTYPE x>" + sitemap(URL),
    sitemap(URL, ROOT + "Other/79289"), sitemap(*([URL] * 301)),
    sitemap(URL) + " " * 256001, "<!ENTITY x 'fake'>" + sitemap(URL),
])
def test_unusable_sitemaps_fail_closed(bad):
    with pytest.raises(watch.WatchError):
        source._links(bad)


def test_rotation_keeps_highest_ids_and_covers_47_roles_in_eight_hours():
    links = [ROOT + f"Developer/{i}" for i in range(80000, 79953, -1)]
    chunks = [source._batch(links, hour) for hour in range(109, 117)]
    assert all(chunk[:2] == links[:2] and len(set(chunk)) == 8 for chunk in chunks)
    assert set().union(*chunks) == set(links)


ARGS = ("https://career.globant.com/sitemap.xml", "Globant", "globant")


def test_source_identity_and_hosted_check_precede_dns(monkeypatch):
    monkeypatch.setattr(source.crawl_pages, "_resolve", lambda _: pytest.fail("Unexpected lookup"))
    for args in [(ARGS[0] + "?extra", *ARGS[1:]), (ARGS[0], "Other", "globant"),
                 (ARGS[0], "Globant", "other")]:
        with pytest.raises(watch.WatchError):
            source.jobs(*args)
    monkeypatch.setattr(source.config, "hosted", lambda: True)
    with pytest.raises(watch.WatchError):
        source.jobs(*ARGS)


def transport(monkeypatch, *, rules="", body=None, status=200, mime="application/xml", detail=None):
    pytest.importorskip("protego")
    host, ip = "career.globant.com", "192.0.2.5"
    requests, waits = [], []
    client = source.httpx.AsyncClient

    def resolve(name):
        assert name == host
        return ip

    async def get(url, address, *, robots=False):
        assert address == ip
        requests.append(url)
        if robots:
            assert url == "https://" + host + "/robots.txt"
            return rules
        if detail:
            return detail(url)
        return page()

    async def handler(request):
        assert request.url.host == ip and request.url.path == "/sitemap.xml"
        assert request.headers["Host"] == host and request.extensions["sni_hostname"] == host
        assert "Cookie" not in request.headers
        requests.append(ARGS[0])
        stream = source.httpx.ByteStream((body or sitemap(URL)).encode())
        return source.httpx.Response(status, stream=stream,
                                     headers={"Content-Type": mime, "Retry-After": "90"})

    def factory(**kwargs):
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        return client(transport=source.httpx.MockTransport(handler), **kwargs)

    async def pause(delay):
        waits.append(delay)

    monkeypatch.setattr(source.config, "hosted", lambda: False)
    monkeypatch.setattr(source.crawl_pages, "_resolve", resolve)
    monkeypatch.setattr(source.crawl_pages, "_get", get)
    monkeypatch.setattr(source.httpx, "AsyncClient", factory)
    monkeypatch.setattr(source.asyncio, "sleep", pause)
    return requests, waits


def test_pins_sitemap_and_detail_and_observes_rate(monkeypatch):
    seen, waits = transport(monkeypatch, rules="User-agent: *\nCrawl-delay: 2\nRequest-rate: 2/10")
    job, = source.jobs(*ARGS)
    assert job.url == URL
    assert seen == ["https://career.globant.com/robots.txt", ARGS[0], URL]
    assert waits == [5, 5]


@pytest.mark.parametrize("kwargs", [
    {"rules": "User-agent: *\nDisallow: /sitemap.xml"},
    {"rules": "User-agent: *\nDisallow: /job/"},
    {"rules": "User-agent: *\nCrawl-delay: 19"}, {"status": 301},
    {"mime": "text/html"}, {"body": " " * 256001},
])
def test_no_details_if_blocked_or_invalid(monkeypatch, kwargs):
    seen, _ = transport(monkeypatch, **kwargs)
    with pytest.raises(watch.WatchError):
        source.jobs(*ARGS)
    assert URL not in seen


def test_never_requests_disallowed_links_and_preserves_verified_job(monkeypatch):
    seen, _ = transport(monkeypatch, rules="User-agent: *\nDisallow: /job/Blocked/",
                        body=sitemap(URL, ROOT + "Blocked/79291", ROOT + "Closed/79290"))
    with pytest.raises(source.extra_boards.DetailLimit) as exc:
        source.jobs(*ARGS)
    assert [row.url for row in exc.value.postings] == [URL]
    assert len(seen) == 4 and all("Blocked" not in url for url in seen)


def test_detail_limit_bounds_successful_reads(monkeypatch):
    links = [URL[:-5] + str(i) for i in range(79100, 79120)]
    def detail(url):
        ident = url.split("/")[-1]
        return page(route_id=ident, jobReqId=ident)
    seen, _ = transport(monkeypatch, body=sitemap(*links), detail=detail)
    with pytest.raises(source.extra_boards.DetailLimit) as exc:
        source.jobs(*ARGS)
    assert len(exc.value.postings) == 8 and len(seen) == 10


@pytest.mark.parametrize("status", [429, 200])
def test_rate_limit_stops_immediately(monkeypatch, status):
    def limited(url):
        raise watch.Limited("90")
    seen, _ = transport(monkeypatch, body=sitemap(URL, ROOT + "Job/79288"),
                        status=status, detail=limited)
    with pytest.raises(watch.Limited) as exc:
        source.jobs(*ARGS)
    assert exc.value.retry_after == "90"
    assert len(seen) == (2 if status == 429 else 3)


def test_mid_batch_rate_limit_keeps_verified_details_and_retry_after(monkeypatch):
    second = ROOT + "Job/79288"

    def detail(url):
        if url == URL:
            return page()
        raise watch.Limited("180")

    seen, _ = transport(monkeypatch, body=sitemap(URL, second, ROOT + "Later/79287"), detail=detail)
    with pytest.raises(source.extra_boards.DetailLimit) as exc:
        source.jobs(*ARGS)
    assert str(exc.value) == "Globant rate limited (HTTP 429)."
    assert isinstance(exc.value.__cause__, watch.Limited)
    assert exc.value.__cause__.retry_after == "180"
    assert [job.url for job in exc.value.postings] == [URL]
    assert seen[2:] == [URL, second]
