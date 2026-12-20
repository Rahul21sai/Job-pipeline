"""Offline fixtures for reviewed Trakstar and Freshteam boards."""
import json

import pytest

from jobfinder.discover import alternate_hosted as hosted


TRAK = """<title>LogiNext jobs | LogiNext openings | LogiNext careers</title>
<div class="js-card js-careers-page-job-list-item" data-href="/jobs/fk0jrmm/">
<a href="/jobs/fk0jrmm/"><h3 class="js-job-list-opening-name" title="Account Manager">Account Manager</h3>
<div class="js-job-list-opening-loc" title="Mumbai, India "><span>Mumbai</span>, <span>India</span></div>
<div class="js-job-list-opening-meta"><span>Full-time</span></div></a></div>"""
FRESH = """<li class="heading"><div class="row">
<a class="job-title" href="/jobs/1d8yS9-LquXv/sales-hrbp">Sales HRBP</a>
<a class="job-desc" href="/jobs/1d8yS9-LquXv/sales-hrbp">Ninjacart is hiring</a>
<a class="location-info" href="/jobs/1d8yS9-LquXv/sales-hrbp">Bangalore, India<br/>Full Time</a>
</div></li>"""


def parse(body, slug="ninjacart"):
    company, url = hosted.TARGETS[slug]
    return hosted.extract(body, url, company, slug)


@pytest.mark.parametrize("slug, body, title, path, location", [
    ("loginext", TRAK, "Account Manager", "/jobs/fk0jrmm/", "Mumbai, India"),
    ("ninjacart", FRESH, "Sales HRBP", "/jobs/1d8yS9-LquXv/sales-hrbp", "Bangalore, India"),
])
def test_published_links_and_locations(slug, body, title, path, location):
    company, url = hosted.TARGETS[slug]
    job, = parse(body, slug)
    assert (job.company, job.source, job.title) == (company, "static:" + slug, title)
    assert job.url == url.split("/jobs")[0].rstrip("/") + path
    assert job.location == location and job.employment_type and not job.posted_at
    assert not hosted.extract(body, url, "Other", slug)
    assert not hosted.extract(body, url + "?next=x", company, slug)
    assert not parse("<template>" + body + "</template>", slug)


@pytest.mark.parametrize("body", [
    TRAK.replace("LogiNext jobs", "Another company jobs"),
    TRAK.replace("fk0jrmm", "fk0jrmx", 1),
    TRAK.replace("Account Manager", "Account Director", 1),
    TRAK.replace("Mumbai", "Pune", 1),
    TRAK.replace("/jobs/", "https://example.com/jobs/"),
    TRAK.replace("Full-time", "Position closed"),
])
def test_trakstar_mismatches(body):
    assert not parse(body, "loginext")


@pytest.mark.parametrize("slug, label", [
    ("bookmyshow", "BookMyShow"), ("whatfix", "Whatfix"),
    ("moengage", "MoEngage Inc"), ("exotel", "Exotel Techcom Pvt Ltd"),
])
def test_indian_boards_require_exact_tenant_and_legal_heading(slug, label):
    company, url = hosted.TARGETS[slug]
    assert not parse(TRAK, slug)
    card = TRAK.replace("LogiNext", label)
    job, = parse(card, slug)
    assert job.company == company
    assert job.url == url + "jobs/fk0jrmm/"
    assert not hosted.extract(card, hosted.TARGETS["loginext"][1], company, slug)


@pytest.mark.parametrize("body", [
    FRESH.replace("Ninjacart", "Another company"),
    FRESH.replace("/sales-hrbp", "/unrelated", 1),
    FRESH.replace("/sales-hrbp", "/sales-hrbp?redirect=x"),
    FRESH.replace("Sales HRBP", "Apply Now"),
    FRESH.replace("</li>", ""),
    FRESH + FRESH.replace("Sales HRBP", "Sales Manager"),
])
def test_freshteam_mismatches(body):
    assert not parse(body)


def test_pepper_content_requires_consistent_card_fields():
    body = """<title>Careers | Pepper Content</title>
    <a class="heading" data-portal-title="salesenablementlead" data-portal-location="Mumbai, India"
       href="/jobs/7Y3ZjXzWjuE8/sales-enablement-lead">
    <div class="pc-job-title">Sales Enablement lead</div>
    <div class="location-info">Mumbai <span>, Full Time</span></div>
    <div class="pc-job-action">Learn More</div></a>"""
    job, = parse(body, "peppercontent")
    assert job.company == "Pepper Content" and job.location == "Mumbai, India"
    assert job.url == "https://peppercontent-talent.freshteam.com/jobs/7Y3ZjXzWjuE8/sales-enablement-lead"
    for old, new in [("salesenablementlead", "different"), ("Mumbai, India", "Pune, India"),
                     ("Pepper Content", "Pepper Cloud"), ("Learn More", "Closed")]:
        assert not parse(body.replace(old, new), "peppercontent")


def test_worker_reads_only_registered_index_and_honors_detail_status(tmp_path, monkeypatch):
    company, url = hosted.TARGETS["ninjacart"]
    monkeypatch.setattr(hosted.config, "ROOT", tmp_path)
    monkeypatch.setattr(hosted.config, "hosted", lambda: False)
    monkeypatch.setattr(hosted.crawl_pages, "_resolve", lambda host: "192.0.2.1")
    fetched = []

    async def fetch(page, address):
        fetched.append(page.url)
        return FRESH * 2

    monkeypatch.setattr(hosted.crawl_pages, "_fetch", fetch)
    with pytest.raises(hosted.static_jobs.ListingError):
        hosted.jobs(url, "Other", "ninjacart")
    job, = hosted.jobs(url, company, "ninjacart")
    assert fetched == [url]
    base = tmp_path / "private/company-review"
    base.mkdir(parents=True)
    (base / "detail-log.jsonl").write_text(json.dumps({"url": job.url, "state": "Gone"}), encoding="utf8")
    assert hosted.jobs(url, company, "ninjacart") == []
