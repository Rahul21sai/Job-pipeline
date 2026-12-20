"""Offline fixtures for reviewed hosted employer boards."""
import json
from datetime import datetime, timedelta, timezone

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


@pytest.mark.parametrize("slug, heading, company", [
    ("gonoise", "Noise", "Noise"),
    ("digitap", "Exciting Careers at Digitap.ai", "Digitap"),
    ("housing", "Housing.com Careers", "Housing.com"),
])
def test_freshteam_anchor_requires_agreeing_tenant_and_card(slug, heading, company):
    body = f"""<title> {heading} </title>
    <a class="heading" href="/jobs/8GlkJLO1dpqI/customer-success-specialist"
       data-portal-title="customersuccessspecialist" data-portal-location="Bengaluru, India"
       data-portal-remote-location=false>
       <div class="job-title">Customer Success Specialist</div>
       <div class="location-info">Bengaluru, Karnataka<br/>Full Time</div></a>"""
    job, = parse(body, slug)
    assert (job.company, job.location, job.employment_type) == (company, "Bengaluru, India", "Full Time")
    assert job.url == f"https://{slug}.freshteam.com/jobs/8GlkJLO1dpqI/customer-success-specialist"
    assert not job.posted_at
    remote = body.replace("Bengaluru, Karnataka", "Remote")
    assert not parse(remote, slug)
    assert not parse(body.replace("=false", "=true"), slug)
    assert parse(remote.replace("=false", "=true"), slug)[0].location == "Remote"
    for old, new in [(heading, "Other"), ("Bengaluru, India", "Mumbai, India"),
                     ("Customer Success Specialist", "Software Engineer"), ("<br/>", " ")]:
        assert not parse(body.replace(old, new), slug)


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


def test_local_freshteam_dates_require_current_identical_listing(tmp_path):
    job, = parse(FRESH)
    today = datetime.now(timezone.utc).date()
    previous = (today - timedelta(days=60)).isoformat()
    detail = dict(company=job.company, title=job.title, source=job.source, location=job.location,
                  board_posting_id=job.board_posting_id, posted_at=previous)
    path = tmp_path / "freshteam-dates.json"

    def check(age=0, url=job.url, **changes):
        path.write_text(json.dumps(dict(checked_on=(today - timedelta(days=age)).isoformat(),
                                        items={url: detail | changes})), encoding="utf8")
        hosted._freshteam_dates([job], tmp_path)
        return job.posted_at

    path.write_text("not json", encoding="utf8")
    hosted._freshteam_dates([job], tmp_path)
    assert not job.posted_at
    assert not check(age=31)
    assert not check(age=-1)
    assert not check(url=job.url + "/")
    assert not check(posted_at="2099-02-01")
    for field in detail:
        assert not check(**{field: "changed"})
    assert check() == previous
    assert check(posted_at=today.isoformat()) == previous


def _kula_html(**overrides):
    job = dict(id=4467, title="Security Engineer", account_id=1291, listed=True,
               kind="internal_and_external", is_confidential=False, on_career_page=True,
               launch_at="2025-01-02T00:00:00Z", end_at=None,
               ats_job=dict(work_type_name="Full time", job_description="$2f",
                            offices=[dict(location="Bengaluru, India")]))
    payload = json.dumps({"jobs": [job | overrides]})
    return ('<link rel="canonical" href="https://careers.kula.ai/cashfree"/>'
            '<script type="application/ld+json">{"@type":"Organization",'
            '"name":"Cashfree Payments India Private Limited"}</script>'
            '<p>Security Engineer</p><a href="/cashfree/4467-security-engineer"><span>Apply Now</span></a>'
            + "".join("<script>self.__next_f.push(" + json.dumps([1, part]) + ")</script>"
                      for part in (payload[:15], payload[15:])))


def test_simform_verified_tenant():
    body = (_kula_html(account_id=1468).replace("cashfree", "simform")
            .replace("Cashfree Payments India Private Limited", "Simform - Product Engineering Company"))
    job, = parse(body, "simform")
    assert job.company == "Simform"
    assert not parse(body.replace("1468", "1291"), "simform")


def test_kula_joins_public_card_and_external_requisition():
    job, = parse(_kula_html(), "cashfree")
    assert (job.source, job.company, job.title) == ("static:cashfree", "Cashfree", "Security Engineer")
    assert job.url == "https://careers.kula.ai/cashfree/4467-security-engineer"
    assert job.location == "Bengaluru, India" and job.employment_type == "Full time"
    assert job.posted_at == "2025-01-02" and job.board_posting_id == "4467"
    assert not job.description


@pytest.mark.parametrize("change", [
    dict(listed=False), dict(kind="internal"), dict(is_confidential=True), dict(on_career_page=False),
    dict(id=44), dict(account_id=1339), dict(title="Unrelated role"), dict(launch_at="not-a-date"),
    dict(launch_at="2099-01-02T12:00:00Z"), dict(end_at="2025-02-03T00:00:00Z"),
])
def test_kula_excludes_wrong_unpublished_or_expired_records(change):
    assert not parse(_kula_html(**change), "cashfree")


@pytest.mark.parametrize("old, new", [
    ("Apply Now", "Closed"), ("<a href=", "<a hidden href="),
    ("/cashfree/4467", "/acko/4467"), ("Cashfree Payments", "Other Payments"),
    ("https://careers.kula.ai/cashfree", "https://careers.kula.ai/growfin"),
    ("<p>Security Engineer</p>", ""), ('<a href=', '<a aria-disabled="true" href='),
])
def test_kula_fails_closed_on_missing_employer_or_public_application(old, new):
    assert not parse(_kula_html().replace(old, new), "cashfree")


def _growthx_html(hidden=None, **updates):
    row = dict(slug="program-director", title="Head of Learning", team="Learning",
               blurb="Lead the program.", location="Bengaluru", workMode="In office", type="Full Time")
    role = row | updates
    data = {"extraRoles": [role], "hiddenSlugs": hidden or []}
    chunk = "5:" + json.dumps(["$", "$Lf", None, data])
    return ('<title>Careers at GrowthX</title><button type="button" class="rl-card group">'
            '<span>Learning</span><h3>Head of Learning</h3><p>Lead the program.</p>'
            '<span>Full-time</span><span>4+ years</span><span>Bengaluru · In office</span>'
            '<span>View role</span></button><script>self.__next_f.push('
            + json.dumps([1, chunk]) + ')</script>')


def test_growthx_uses_the_reviewed_destination_on_a_current_card():
    job, = parse(_growthx_html(), "growthx")
    assert job.url == "https://careers.growthx.club/head-of-learning-programs"
    assert job.company == "GrowthX" and job.board_posting_id == "program-director"
    assert job.location == "Bengaluru" and job.employment_type == "Full-time"
    assert job.title == "Head of Learning" and not job.posted_at


@pytest.mark.parametrize("updates", [
    dict(slug="new-slug"), dict(hidden=["program-director"]), dict(location="Mumbai"),
    dict(title="Replacement role"), dict(workMode="Remote"), dict(team="Other"),
])
def test_growthx_does_not_use_unknown_hidden_or_changed_routes(updates):
    assert not parse(_growthx_html(**updates), "growthx")


def test_growthx_requires_an_enabled_visible_role_button():
    assert not parse(_growthx_html().replace("View role", "Position closed"), "growthx")
    assert not parse(_growthx_html().replace("<button ", "<button disabled "), "growthx")
    assert not parse(_growthx_html().replace("<button ", "<button hidden "), "growthx")
