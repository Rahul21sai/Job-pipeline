"""Synthetic employer listings and a stubbed robots-aware transport only."""
import json

import pytest

from jobfinder.discover import darwinbox as db
from jobfinder.discover import extra_registry


def url(slug, ident="a1234567890abc"):
    return f"https://{slug}.darwinbox.in/ms/candidatev2/main/careers/jobDetails/{ident}"


def scripbox(link, title="Data Engineer"):
    return f"""<a class="jobrow" href="{link}"><div class="ttl"><h3 class="jt">{title}</h3></div>
        <div class="meta"><span>Data</span><span>Pune</span><span>Full Time</span></div>
        <span class="go">Apply</span></a>"""


def lendingkart(ident):
    return f"""<div class="e-loop-item type-job status-publish job-location-new-delhi">
        <div><h2 class="elementor-heading-title">Credit &amp; Risk Analyst</h2></div>
        <a class="elementor-button-link" href="{url('hrlendingkart', ident)}">Apply</a></div>"""


def test_scripbox_requires_a_matching_individual_posting_and_title():
    link = url("scripbox")
    html = "".join([
        scripbox(link + "?from=all"), scripbox(link),
        scripbox(url("different-employer")), scripbox(link + "/other"),
        scripbox(link.replace(".in/", ".in.example.org/")),
        scripbox(link.replace("jobDetails/a1234567890abc", "home")),
        scripbox(url("scripbox", "a1111111111111"), "Apply Now"),
        f'<a href="{url("scripbox", "a2222222222222")}">Not a card</a>',
    ])
    rows, more = db.extract(html, "scripbox", "Scripbox")
    assert len(rows) == 1 and not more
    role = rows[0]
    assert (role.company, role.title, role.location) == ("Scripbox", "Data Engineer", "Pune")
    assert role.board_posting_id == "a1234567890abc" and role.employment_type == "Full Time"
    assert role.source == "darwinbox:scripbox" and role.description_is_summary


def test_sonata_embedded_jobs_match_their_links_across_script_chunks():
    row = {"id": "a1234567890abc", "title": "Cloud Engineer", "type": "Permanent",
           "code": "ABC-100", "locations": [{"label": "Pune, India"}], "url": url("sonataone")}
    records = [row, dict(row, id="incorrect"), dict(row, url=url("hrlendingkart"))]
    payload = json.dumps({"jobs": records})
    html = "".join("<script>self.__next_f.push(" + json.dumps([1, part]) + ")</script>"
                   for part in (payload[:55], payload[55:]))
    roles, more = db.extract(html, "sonataone", "Sonata Software")
    assert not more and len(roles) == 1
    assert roles[0].location == "Pune, India" and roles[0].requisition_id == "ABC-100"
    assert roles[0].employment_type == "Permanent"
    assert db.extract("<script>self.__next_f.push(no_json)</script>", "sonataone",
                      "Sonata Software") == ([], False)


def test_lendingkart_checks_only_the_reviewed_pages_and_deduplicates(monkeypatch):
    calls = []
    page_one = db.TARGETS["hrlendingkart"][1]
    first = lendingkart("a1111111111111")
    second = lendingkart("a2222222222222")
    html = {page_one: first + f'<link rel="next" href="{db._SECOND}">',
            db._SECOND: first + second + '<link rel="next" href="https://other.example/jobs">'}

    async def fetch(page, address):
        calls.append((page.url, address))
        return html[page.url]

    monkeypatch.setattr(db.config, "hosted", lambda: False)
    monkeypatch.setattr(db.crawl_pages, "_resolve", lambda host: "pinned")
    monkeypatch.setattr(db.crawl_pages, "_fetch", fetch)
    raw = dict(provider="darwinbox", company="Lendingkart", slug="hrlendingkart", evidence=[page_one])
    board = extra_registry._board(raw)
    assert board.key == "darwinbox:hrlendingkart" and board.url == page_one
    assert extra_registry._board(dict(raw, company="Other Employer")) is None
    roles = board.fetch()
    assert len(roles) == 2 and roles[0].location == "New Delhi"
    assert roles[0].fingerprint != roles[1].fingerprint
    assert roles[0].title == "Credit & Risk Analyst"
    assert calls == [(page_one, "pinned"), (db._SECOND, "pinned")]
    assert db.extract(html[db._SECOND], "hrlendingkart", "Lendingkart")[1] is False
    html[db._SECOND] = "<html>Page format changed</html>"
    with pytest.raises(db.SearchError) as failure:
        board.fetch()
    assert [row.url for row in failure.value.postings] == [roles[0].url]


def test_unknown_company_and_empty_pages_fail_closed(monkeypatch):
    async def fetch(page, address):
        return "<html>Page format changed</html>"

    monkeypatch.setattr(db.config, "hosted", lambda: False)
    monkeypatch.setattr(db.crawl_pages, "_resolve", lambda host: "pinned")
    monkeypatch.setattr(db.crawl_pages, "_fetch", fetch)
    with pytest.raises(db.ListingError, match="Unrecognized"):
        db.jobs("sonataone", "Other employer")
    with pytest.raises(db.ListingError, match="No verified"):
        db.jobs("scripbox", "Scripbox")
    monkeypatch.setattr(db.config, "hosted", lambda: True)
    with pytest.raises(db.ListingError, match="local workspace"):
        db.jobs("scripbox", "Scripbox")
