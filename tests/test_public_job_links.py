"""Offline coverage for employer indexes and PyjamaHR detail validation."""
import json

import pytest

from jobfinder import watch
from jobfinder.discover import public_job_links as c


def rows(key, html):
    return c.extract(html, c.TARGETS[key][1], key)


def test_remote_links_require_exact_host_and_named_department():
    uuid = "12345678-1234-1234-1234-123456789abc"
    link = "https://apply.remote.com/jobs/" + uuid
    card = f'<li><a href="{link}"><span class="abc_title">AI Engineer</span></a></li>'
    page = ('<title>Join our team | Remote</title><section aria-labelledby="department-ats:department:xy">'
            '<div><h2 id="department-ats:department:xy">Engineering</h2></div>'
            f'<ul>{card}{card}</ul></section>')
    job, = rows("remotecom", page)
    assert (job.url, job.department, job.location) == (link, "Engineering", "Remote")
    assert job.title == "AI Engineer" and job.board_posting_id == uuid
    assert not rows("remotecom", page.replace(".com/jobs", ".com.fake/jobs"))
    assert not rows("remotecom", page.replace("AI Engineer", "Talent Pool"))
    assert not rows("remotecom", page.replace("AI Engineer", "Business Analyst", 1))
    assert not rows("remotecom", page.replace("aria-labelledby", "aria-label"))


def test_rupeek_only_committed_employer_cards():
    page = ('<title>Join our team | Rupeek | Careers</title><template id="B:1"></template>'
            '<div hidden id="S:1"><a href="https://www.linkedin.com/jobs/view/eng-at-rupeek-1234567890">'
            '<div><p>Engineer</p><p>Location: Pune</p><p>2 days ago</p></div></a></div>'
            '<script>$RC("B:1","S:1")</script>')
    role, = rows("rupeek", page)
    assert (role.company, role.title, role.location) == ("Rupeek", "Engineer", "Pune")
    assert not rows("rupeek", page.replace("$RC", "$OTHER"))
    assert not rows("rupeek", page.replace("-at-rupeek-", "-at-other-"))
    assert not rows("rupeek", page.replace("2 days", "3 years"))
    assert not rows("rupeek", page.replace("2 days", "90 days"))


def test_scaler_exact_card_and_age():
    page = ('<title>Careers | Scaler</title><div class="opening__blocks__one">'
            '<a href="/careers/ai-engineer"><p>Posted 2 days ago</p>'
            '<div><h3 class="opening__blocks__heading">AI Engineer</h3></div>'
            '<div class="opening__blocks__bottom"><p>Teaching - Pune - Full time</p></div></a></div>')
    job, = rows("scaler", page)
    assert job.url == "https://www.scaler.com/careers/ai-engineer"
    assert job.location == "Pune" and job.employment_type == "Full time"
    assert not rows("scaler", page.replace("2 days", "over 1 year"))
    assert not rows("scaler", page.replace("2 days", "18 months"))
    assert not rows("scaler", page.replace('href="/careers', 'href="//careers'))
    assert not rows("scaler", page.replace("<a ", "<a hidden "))


def test_rentomojo_identity_expiry_and_application():
    url = c.TARGETS["rentomojo"][1]
    data = {"@type": "JobPosting", "identifier": {"value": 123456}, "title": "Data Analyst",
            "hiringOrganization": {"name": "Rentomojo"}, "directApply": True,
            "jobLocation": {"address": {"addressLocality": "Pune"}},
            "datePosted": "2021-01-01T12:00:00+00:00", "validThrough": "2099-01-01T12:00:00+00:00"}
    page = (f'<title>Data Analyst | Apply now</title><link rel="canonical" href="{url}">'
            f'<script type="application/ld+json">{json.dumps(data)}</script>'
            '<a href="/careers?company=Rentomojo&job_id=123456&source=direct">Apply</a>')
    job, = rows("rentomojo", page)
    assert job.board_posting_id == "123456" and job.source_expires_at
    for old, new in [("2099", "2022"), ("Rentomojo", "Other"), ("job_id=123456", "job_id=999999"),
                     ("Apply</a>", "Closed</a>"), ("canonical", "other")]:
        assert not rows("rentomojo", page.replace(old, new))


def test_unapproved_origin_never_fetches(monkeypatch):
    monkeypatch.setattr(c.config, "hosted", lambda: False)
    monkeypatch.setattr(c.enterprise_cards, "_reader", lambda *_: pytest.fail("unexpected request"))
    with pytest.raises(watch.WatchError):
        c.jobs("https://remote.com/openings?other", "Remote", "remotecom")
    with pytest.raises(watch.WatchError):
        c.jobs(c.TARGETS["scaler"][1], "Other", "scaler")
