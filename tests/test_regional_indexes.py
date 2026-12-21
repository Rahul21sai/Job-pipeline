from unittest.mock import patch

import pytest

from jobfinder import watch
from jobfinder.discover import regional_indexes as feeds


def test_gds_filters_out_the_parent_company_and_foreign_tenants():
    card = ('<tr class="data-row"><td><a class="jobTitle-link" href="/ey/job/Dev/1234567/">'
            'GDS Data Engineer</a></td><td class="jobLocation">Bengaluru, KA, IN, 560016</td></tr>')
    rows = feeds.parse(card + card, "ey-gds")
    assert len(rows) == 1
    assert rows[0].url == "https://careers.ey.com/ey/job/Dev/1234567/"
    assert rows[0].location == "Bengaluru, KA, India, 560016"
    for bad in [card.replace("GDS ", ""), card.replace(", IN,", ", US,"),
                card.replace("/ey/", "//example.org/"), card.replace("/Dev/", "/Dev%2F/"),
                card.replace("Engineer", "Engineer - Position filled"), f"<template>{card}</template>"]:
        assert not feeds.parse(bad, "ey-gds")


def test_dmart_requires_location_bound_to_the_same_posting():
    card = ('<li class="job-tile"><a class="jobTitle-link" href="/ASL/job/Analyst/1234567/">'
            'Financial Analyst</a><div id="job-1234567-desktop-section-location-value">Pune</div></li>')
    assert feeds.parse(card, "dmart")[0].board_posting_id == "1234567"
    assert not feeds.parse(card.replace("job-1234567-", "job-7654321-"), "dmart")
    assert not feeds.parse(card.replace("/ASL/job/", "/ey/job/"), "dmart")


def test_finoit_needs_distinct_title_detail_and_application_control():
    card = ('<div class="toggle"><h3>Full-Stack Engineer (Work From Home)</h3>'
            '<div class="dang-inner-html">' + "Build software. " * 12 + '</div>'
            '<button app-data="career-modal">Apply</button></div>')
    job, = feeds.parse(card, "finoit")
    assert job.url.endswith("#:~:text=Full%2DStack%20Engineer%20%28Work%20From%20Home%29")
    assert job.location == "Remote"
    for bad in [card + card, card.replace("career-modal", "other"), card.replace("Apply", "Closed"),
                card.replace("Build software.", "Job expired."), card.replace("button ", "button disabled ")]:
        assert not feeds.parse(bad, "finoit")


def test_excellent_webworld_links_only_the_matching_detail():
    card = ('<div class="android-developer"><div class="vacancy-description"><h3>AI Engineer</h3>'
            '<p><span class="career-location"></span>Delhi</p>'
            '<a data-bs-toggle="collapse" aria-controls="role-17" href="#role-17">More</a></div>'
            '<div data-bs-target="#apply-for-job-popup"><a>Apply Now</a></div>'
            '<div id="role-17" class="collapse">' + "Train models. " * 12 + '</div></div>')
    job, = feeds.parse(card, "excellent-webworld")
    assert job.url.endswith("#role-17:~:text=AI%20Engineer")
    assert job.location == "Delhi"
    assert not feeds.parse(card.replace('id="role-17"', 'id="role-18"'), "excellent-webworld")


def test_flipspaces_identity_requires_the_reviewed_tenant():
    card = ('<title>Flipspaces Design Labs Inc</title><div id="job_table">'
            '<a href="/jobs/1234567" aria-label="Engineer in New York, NY">'
            '<span class="name">Engineer</span><div class="job-location">New York</div></a></div>')
    assert feeds.parse(card, "flipspaces")[0].location == "New York, NY"
    assert not feeds.parse(card.replace("Flipspaces", "Different"), "flipspaces")
    assert not feeds.parse(card.replace("/jobs/", "https://other.org/jobs/"), "flipspaces")
    with patch.object(feeds.enterprise_cards, "_reader") as net:
        with pytest.raises(watch.WatchError):
            feeds.jobs("https://other.org/", "Flipspaces", "flipspaces")
        net.assert_not_called()


def test_inline_cards_require_detailed_roles_and_active_controls():
    desc = "Build model pipelines and applications. " * 6
    cards = {
        "appstrail": ('<a href="/contact" class="career_item">'
                      '<div class="text-size-medium">Architect</div><div>Apply Now</div>'
                      f'<p>{desc}</p></a>'),
        "concetto-labs": ('<div class="accordion-item"><span class="new-primary-gradient-title">'
                          'QA Engineer</span>Position 02<a href="#career-inquiry-form">Apply Now</a>'
                          f'<div class="accordion-content" id="accordian-2">{desc}</div></div>'),
        "aye-finance": ('<div class="rounded-[28px]"><h3>Manager</h3><span>IT</span>'
                        '<span>Full-time</span><span>Bengaluru</span><button>View Details</button>'
                        f'<p>&lt;p&gt;{desc}&lt;/p&gt;</p><button>Apply Now</button></div>'),
        "arya-ai": ('<div class="flex-vertical-32"><h3 class="car_h3">Scientist</h3>'
                    '<a href="https://wellfound.com/jobs/1234567-scientist">Apply now</a>'
                    f'<div>{desc}</div></div>'),
    }
    for slug, card in cards.items():
        job, = feeds.parse(card, slug)
        assert ":~:text=" in job.url
        assert "Build model" in job.description
        assert "<p>" not in job.description
        assert not feeds.parse(card.replace("Apply", "View"), slug)
        assert not feeds.parse(card.replace(desc, "Job closed. " * 12), slug)
        assert not feeds.parse(card + card, slug)
    assert not feeds.parse(cards["appstrail"].replace(desc, "Sed auctor " * 18), "appstrail")
    assert not feeds.parse(cards["concetto-labs"].replace("Position 02", "Position 00"), "concetto-labs")


def _dmart_card(number):
    key = str(number + 1000000)
    return (f'<li class="job-tile" data-row-index="{number}">'
            f'<a class="jobTitle-link" href="/ASL/job/Dev/{key}/">Developer {number}</a>'
            f'<div id="job-{key}-desktop-section-location-value">Pune</div>'
            f'<div id="job-{key}-desktop-section-date-value">10 Mar 2026</div></li>')


def _dmart_index():
    return (''.join(_dmart_card(i) for i in range(1, 26))
            + '<span id="tile-search-results-label">Showing 1 to 25 of 26 Jobs</span>'
            '<button id="tile-more-results">More Search Results</button>'
            '<script>searchQuery: "?q=&sortColumn=referencedate&sortDirection=desc",'
            ' apiEndpoint: "tile-search-results", jobRecordsPerPage: parseInt("25")</script>')


def _ey_card(key):
    return ('<tr class="data-row"><td><a class="jobTitle-link"'
            f' href="/ey/job/Dev/{key}/">GDS Software Developer</a></td>'
            '<td class="jobLocation">Kochi, KL, IN, 682303 +2 more...</td></tr>')


def _ey_page_link(number):
    offset = (number - 1) * 25
    return (f'<a href="?q=GDS&amp;locationsearch=India&amp;startrow={offset}"'
            f' title="Page {number}">{number}</a>')


def _run(slug, pages, requested, details=None):
    company, url = feeds.TARGETS[slug]

    async def reader(origin):
        assert origin == url

        async def read(link):
            requested.append(link)
            value = pages[len(requested) - 1]
            if isinstance(value, Exception):
                raise value
            return value
        return read

    with (patch.object(feeds.config, "hosted", return_value=False),
          patch.object(feeds.enterprise_cards, "_reader", reader),
          patch.object(feeds.static_jobs, "_check_details", side_effect=details or (lambda rows, base: rows))):
        return feeds.jobs(url, company, slug)


def test_dmart_paginates_only_with_matching_controls_and_row_indexes():
    calls = []
    rows = _run("dmart", [_dmart_index(), _dmart_card(26)], calls)
    assert len(rows) == 26
    assert rows[-1].posted_at == "2026-03-10"
    assert calls == ["https://careers.dmartindia.com/search/",
                     "https://careers.dmartindia.com/tile-search-results/"
                     "?q=&sortColumn=referencedate&sortDirection=desc&startrow=25"]
    for pages in [[_dmart_index(), _dmart_card(31)], [_dmart_index().replace('"tile-search-results"', '"evil"')]]:
        with pytest.raises(feeds.extra_boards.DetailLimit) as exc:
            _run("dmart", pages, [])
        assert len(exc.value.postings) == 25


def test_ey_requires_an_exact_visible_same_search_link_and_dedupes():
    calls = []
    a, b = _ey_card(1000234), _ey_card(1000235)
    rows = _run("ey-gds", [a + _ey_page_link(2), a + b], calls)
    assert len(rows) == 2
    assert rows[0].location == "Kochi, KL, India, 682303"
    assert calls == [feeds.TARGETS["ey-gds"][1], feeds.TARGETS["ey-gds"][1] + "&startrow=25"]
    for bad in [_ey_page_link(3), _ey_page_link(2).replace("India", "Canada"),
                _ey_page_link(2).replace("?q=", "https://example.org/?q="),
                "<template>" + _ey_page_link(2) + "</template>"]:
        calls = []
        assert len(_run("ey-gds", [a + bad], calls)) == 1
        assert len(calls) == 1


def test_preserve_only_verified_jobs_on_interruption_or_page_limit():
    first = _ey_card(1000234) + _ey_card(1000235) + _ey_page_link(2)
    for problem in [watch.Limited(30), TimeoutError(), "<html>format changed</html>"]:
        with pytest.raises(feeds.extra_boards.DetailLimit) as exc:
            _run("ey-gds", [first, problem], [], lambda rows, base: rows[1:])
        assert [j.board_posting_id for j in exc.value.postings] == ["1000235"]
    calls = []
    with (patch.dict(feeds._PAGE_LIMITS, {"ey-gds": 1}),
          pytest.raises(feeds.extra_boards.DetailLimit) as exc):
        _run("ey-gds", [first], calls)
    assert len(calls) == 1
    assert len(exc.value.postings) == 2


def test_unverified_or_changed_index_is_an_explicit_error():
    with pytest.raises(watch.WatchError, match="No verified"):
        _run("finoit", ["<html>new page</html>"], [])
    with pytest.raises(watch.WatchError, match="detail availability"):
        _run("dmart", [_dmart_card(1)], [], lambda rows, base: [])
