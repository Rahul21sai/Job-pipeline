"""Only Inshorts' current public Zoho rows can create static openings."""
import pytest

from jobfinder.discover import alternate_cards, static_jobs


SOURCE = ("https://inshorts.zohorecruit.com/careers", "Inshorts", "inshorts")
KEY = "348389000004040067"
WIDGET = "348389000000127129"


def page(*rows):
    return ('<title>Inshorts - Careers</title><table id="zr-joblist-container"><tbody>'
            + "".join(rows) + "</tbody></table>")


def row(key=KEY, name="Content Specialist"):
    return f"""<tr id="zr-joblist-detail_{key}" class="jobDetailRow" data-rowid="{key}" data-wid="{WIDGET}">
       <td><a class='jobdetail' href='/recruit/PortalDetail.na?iframe=true&amp;digest=sample.public-widget.id--&amp;jobid={key}&amp;widgetid={WIDGET}&amp;embedsource=CareerSite'>{name}</a></td>
       <td>Full time</td><td>Noida</td><td title="Introduction">Editorial role</td>
       <td><input type="button" id="zr-list-smart-applybtn" value="Apply Now" /></td></tr>"""


def test_inshorts_keeps_visible_detail_link_and_ids_distinct():
    other = "348389000004040044"
    first, second = static_jobs.extract(page(row(), row(other), row()), *SOURCE)
    assert first.title == "Content Specialist" and first.company == "Inshorts"
    assert first.location == "Noida" and first.employment_type == "Full time"
    assert first.description == "Editorial role" and first.description_is_summary
    assert first.board_posting_id == KEY and first.source == "static:inshorts"
    assert first.url.startswith("https://inshorts.zohorecruit.com/recruit/PortalDetail.na?")
    assert f"&jobid={KEY}&widgetid={WIDGET}" in first.url
    assert first.fingerprint != second.fingerprint


@pytest.mark.parametrize("before,after", [
    ("<tr ", "<tr hidden "), ("<input ", "<input disabled "), ("Apply Now", "Closed"),
    ("Inshorts - Careers", "Generic careers"), ("jobDetailRow", "closed"),
    ("Editorial role", "Position closed"), ("jobid=", "jobid=9"), ("widgetid=", "widgetid=9"),
    ("sample.public-widget.id--", "x&redirect=https://example.org"),
    ("'/recruit/", "'https://example.org/recruit/"), ("Noida", "Other"),
    ("Full time", "Talent Pool"), ("zr-joblist-container", "Other"),
])
def test_inshorts_rejects_cross_tenant_links_and_closed_or_inactive_rows(before, after):
    assert not alternate_cards.extract(page(row()).replace(before, after), *SOURCE)


def test_inshorts_rejects_conflicting_ids_and_unapproved_employer_routes():
    assert not alternate_cards.extract(page(row(), row(name="Other position"), row()), *SOURCE)
    url, company, slug = SOURCE
    for args in [(url + "?other", company, slug), (url, "Other", slug), (url, company, "other")]:
        assert not alternate_cards.extract(page(row()), *args)
