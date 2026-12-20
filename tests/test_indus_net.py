"""Strict matching for the Indus Net Freshteam layout."""
import pytest

from jobfinder.discover.static_jobs import extract


SOURCE = ("https://indusnet.freshteam.com/jobs", "Indus Net Technologies", "indus-net")


def page():
    return """<meta property="og:title" content="Careers - Indus Net Technologies Ltd">
      <ul class="job-list"><li class="heading">
        <a href="/jobs/AbCde12345-_/role" class="job-title">Engineer</a>
        <a href="/jobs/AbCde12345-_/role" class="job-desc text">Write software.</a>
        <a href="/jobs/AbCde12345-_/role" class="location-info">
        <span>Kolkata, West Bengal</span><br/><span>Full Time</span></a></li></ul>"""


def test_joint_title_description_and_location_share_one_reference():
    job, = extract(page(), *SOURCE)
    assert job.title == "Engineer" and job.description == "Write software."
    assert job.board_posting_id == "AbCde12345-_" and job.employment_type == "Full Time"
    assert job.url == SOURCE[0] + "/AbCde12345-_/role"
    assert job.location == "Kolkata, West Bengal" and job.source == "static:indus-net"
    url, company, slug = SOURCE
    assert not extract(page(), url, "Other", slug)
    assert not extract(page(), url + "?other", company, slug)
    assert not extract(page(), url, company, "other")


@pytest.mark.parametrize("before,after", [
    ("<li ", "<li hidden "), ("Careers - Indus", "Careers - Other"),
    ('/role" class="location-info', '/wrong" class="location-info'),
    ('/role" class="job-title', '?id=invalid" class="job-title'),
    ("Engineer", "Position closed"), ("Write software.", "No longer accepting applications."),
    ("Full Time", ""), ("/jobs/", "https://example.com/jobs/"),
])
def test_no_foreign_or_closed_indus_net_links(before, after):
    assert not extract(page().replace(before, after), *SOURCE)
