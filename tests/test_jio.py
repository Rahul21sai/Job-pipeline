"""Synthetic public Jio listing cards only."""
from html import escape

import pytest

from jobfinder.discover import jio

ARGS = (jio.URL, "Jio", "jio")
LINK = ("frmjobdescription.aspx?JBTITLE=" + "a+" * 11 + "==&jbID=" + "b/" * 11
        + "==&funcCode=" + jio._ENGINEERING)


def listing(index=0, code="12345678", title="L2 Engineer", city="Mumbai", date="04 Jan 2025",
            href=LINK, category="Engineering & Technology"):
    prefix = "MainContent_lstJoblist_"
    return f"""
        <a id="aJobDesc"><h2>
         <a id="{prefix}hylUser_{index}" href="{escape(href)}">{title} ( {code} )</a>
        </h2></a>
        <p><span id="{prefix}Label2_{index}"> {city}</span> |&nbsp;
        <span id="{prefix}lblfunctional_{index}">{escape(category)}</span> |
        Posted <span id="{prefix}Label1_{index}">{date}</span></p><hr>"""


def test_public_jobs_preserve_opaque_arguments_and_separate_requisitions():
    html = (listing() + listing(1, code="87654321", href=LINK.replace("b/", "q/"))
            + listing(2) + listing(3, code="76543211") + '<a href="frmLogin.aspx">Apply</a>')
    first, second = jio.extract(html, *ARGS)
    assert first.company == "Jio" and first.source == "static:jio"
    assert first.title == "L2 Engineer" and first.location == "Mumbai"
    assert first.url == "https://careers.jio.com/" + LINK
    assert first.posted_at == "2025-01-04"
    assert first.board_posting_id == first.req_id == first.requisition_id == "12345678"
    assert second.title == first.title and first.fingerprint != second.fingerprint


def test_incomplete_card_cannot_reuse_adjacent_location_or_date():
    missing = listing().replace("Label2_0", "other")
    row, = jio.extract(missing + listing(1, code="55555555", city="Pune"), *ARGS)
    assert row.location == "Pune" and row.req_id == "55555555"
    assert not jio.extract(listing() + listing(city="Pune"), *ARGS)


@pytest.mark.parametrize("change", [
    {"date": "31 Feb 2025"}, {"date": "12 Aug 3000"}, {"code": "unknown"},
    {"category": "Freelance"}, {"href": "//other.example/" + LINK},
    {"href": LINK + "&extra=value"}, {"href": LINK.replace("jbID", "other")},
    {"href": LINK.replace(jio._ENGINEERING, "another")}, {"href": "javascript:void(0)"},
])
def test_only_dated_public_engineering_detail_links(change):
    assert jio.extract(listing(**change), *ARGS) == []


def test_exact_list_and_employer_required():
    for args in ((jio.URL + "#anchor", "Jio", "jio"),
                 (jio.URL, "Other", "jio"), (jio.URL, "Jio", "other")):
        assert jio.extract(listing(), *args) == []
