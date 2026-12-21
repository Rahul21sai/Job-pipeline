"""Positive and adversarial fixtures for reviewed inline employer listings."""
import json
from urllib.parse import unquote

import pytest

from jobfinder import watch
from jobfinder.discover import extra_registry, vacancy_cards as cards
from jobfinder.discover.base import canonical_job_url


def html(slug, source):
    return f"<title>{slug} careers</title>" + source


def test_direct_links_bind_department_title_and_host():
    link = "https://zetwerk.sensehq.com/careers/jobs/12345"
    item = f"""<div class="job-listing" data-department="Zetwerk Corporate" data-location="Pune">
      <h3 class="job-title">Software Engineer</h3><p class="job-location">Pune</p>
      <a href="{link}">Apply Now</a></div>"""
    for bad in [item.replace("Zetwerk Corporate", "Partner Ltd"), item.replace("sensehq.", "sensehq.other."),
                item.replace(">Pune", ">Paris"), item.replace("Apply Now", "Closed")]:
        assert not cards.extract(html("zetwerk", bad), "zetwerk")
    result, = cards.extract(html("zetwerk", item), "zetwerk")
    assert result.url == link and result.board_posting_id == "12345"
    assert not cards.extract(html("zetwerk", item + item.replace("Software", "Security")), "zetwerk")
    assert not cards.extract(html("unrelated", item), "zetwerk")


def test_pepperfry_requires_reviewed_darwinbox_tenant():
    box = """<div class="crpg-opn-listitem"><span class="crpg-opn-listitem-ttl">Designer</span>
      <span class="crpg-opn-listitem-location text-sm">Mumbai</span>
      <a href="https://trendsys.darwinbox.in/ms/candidate/careers/a695b9cb07a81b">View Job Description</a></div>"""
    assert cards.extract(html("pepperfry", box), "pepperfry")[0].location == "Mumbai"
    assert not cards.extract(html("pepperfry", box.replace("trendsys", "other")), "pepperfry")


def test_inline_titles_are_distinct_and_ambiguous_or_disabled_cards_are_held():
    item = """<details id="fde" class="role"><summary><span class="status">Open · 1 position</span>
        <h3>AI &amp; Data - Engineer</h3><p class="role-summary">Build models.</p></summary>
        <a href="mailto:jobs@example.org">Apply for this role</a></details>"""
    second = item.replace("fde", "sdr").replace("AI &amp; Data - Engineer", "Sales Representative")
    first, other = cards.extract(html("bluepi", item + second), "bluepi")
    assert first.url.endswith("#fde:~:text=AI%20%26%20Data%20%2D%20Engineer")
    assert canonical_job_url(first.url) != canonical_job_url(other.url)
    assert first.title in unquote(first.url) and "mailto:" not in first.url
    for bad in [item + item, item.replace("Open", "Closed"), item.replace("<a ", "<a hidden "),
                item.replace("<details", "<details inert"), item.replace("Apply for this role", "Send CV")]:
        assert not cards.extract(html("bluepi", bad), "bluepi")


def test_zerodha_public_json_skips_partner_and_malformed_rows():
    item = dict(name="software-engineer", job_title="Software Engineer", description="Backend engineering. " * 10,
                location="Bangalore")
    payload = dict(success=True, count=3, data=[item, dict(item, name="role-two", description="Peakst8 " * 20), None])
    role, = cards.extract(payload, "zerodha")
    assert role.source == "static:zerodha" and role.board_posting_id == "software-engineer"
    assert role.url == "https://careers.zerodha.com/#:~:text=Software%20Engineer"
    assert canonical_job_url(role.url)
    assert not cards.extract(dict(payload, count=2), "zerodha")
    assert not cards.extract(dict(payload, success=False), "zerodha")
    assert not cards.extract(dict(payload, count=1, data=[dict(item, description="Position filled " * 10)]), "zerodha")


def test_brainvire_visible_card_requires_active_matching_job_schema():
    job = {"@type": "JobPosting", "hiringOrganization": {"name": "Brainvire"}, "datePosted": "2025-05-01",
           "title": "Data Scientist", "validThrough": "2099-02-18"}
    page = html("brainvire", f"""<script type="application/ld+json">{json.dumps({"@graph": [job]})}</script>
    <div class="role"><h3>Data Scientist<span>Data</span></h3>
    <span>Location <b>Ahmedabad</b></span><span>Openings <b>1</b></span>
    <a data-ms="Application: Data Scientist">Apply now</a></div>""")
    assert cards.extract(page, "brainvire")[0].posted_at == "2025-05-01"
    for invalid in [page.replace("2099", "2020"), page.replace("Application:", "Closed:"), page.replace("<b>1", "<b>0")]:
        assert not cards.extract(invalid, "brainvire")


def test_modal_must_match_visible_requisition_and_title():
    content = html("appinventiv", """
      <li class="jobpos" data-id="188"><a data-target="#JobModal188"><span class="pos-name">Engineer</span>
      <span class="location">Noida</span></a></li>
      <div class="modal job_modal" aria-hidden="true" role="dialog" id="JobModal188" data-job-id="188">
        <div class="careersubmit" data-text="Engineer" data-job-id="188"><button>Apply Now</button></div></div>""")
    assert cards.extract(content, "appinventiv")[0].board_posting_id == "188"
    assert not cards.extract(content.replace('data-text="Engineer"', 'data-text="Other"'), "appinventiv")
    assert not cards.extract(content.replace("data-id=\"188\"", "data-id=\"187\""), "appinventiv")


def test_sourcefuse_button_must_be_specific_to_open_role():
    page = html("sourcefuse", """
    <div class="sf-jobs__item"><span class="sf-jobs__title-text">Analyst</span>
    <span class="sf-jobs__meta-text">Chennai, India</span><span class="sf-jobs__meta-text">2 Positions</span>
    <button class="sf-jobs__apply" data-job-title="Analyst">Apply Now</button></div>""")
    assert cards.extract(page, "sourcefuse")[0].location == "Chennai, India"
    assert not cards.extract(page.replace("2 Positions", "0 Positions"), "sourcefuse")
    assert not cards.extract(page.replace("data-job-title", "data-other"), "sourcefuse")


def test_adapter_rejects_url_or_company_drift_and_hosted_execution(monkeypatch):
    company, url = cards.TARGETS["bluepi"]
    monkeypatch.setattr(cards.config, "hosted", lambda: False)
    with pytest.raises(watch.WatchError):
        extra_registry.Board("static", "bluepi", company, url=url + "/other").fetch()
    with pytest.raises(watch.WatchError):
        cards.jobs(url, "Other", "bluepi")
    monkeypatch.setattr(cards.config, "hosted", lambda: True)
    with pytest.raises(watch.WatchError):
        cards.jobs(url, company, "bluepi")


def test_features_are_bound_to_the_employer_and_requisition():
    page = """<title>TCS Peru Careers</title><div data-dl-title="Featured Jobs"><div role="listitem">
      <a class="industry-links" href="https://www.linkedin.com/jobs/view/1234567890/%20">Java Developer</a>
      </div></div>"""
    role, = cards.extract(page, "tcs")
    assert role.location == "Peru" and role.url == "https://www.linkedin.com/jobs/view/1234567890/"
    for other in [page.replace("Featured Jobs", "Similar roles"), page.replace("Peru", "Other"),
                  page.replace("linkedin.com", "linkedin.com.example.org")]:
        assert cards.extract(other, "tcs") == []


def test_first_party_card_repeated_across_tabs_is_one_opening():
    title = "<title>HyperVerge Career Opportunity</title>"
    card = """<div class="job-col"><p class="job-title">Deep Learning Intern</p>
        <div><div><p><span>Bengaluru</span></p><p><span>Full-time</span></p></div>
        <a href="https://www.linkedin.com/jobs/view/1234567890/?tracking=true">Apply Now</a></div></div>"""
    result, = cards.extract(title + card * 2, "hyperverge")
    assert result.title == "Deep Learning Intern" and result.location == "Bengaluru"
    assert "tracking" not in result.url
    assert not cards.extract(title + card.replace("Apply Now", "Closed"), "hyperverge")
    assert not cards.extract(title + card + card.replace("Bengaluru", "Delhi"), "hyperverge")


def test_weboccult_requires_positive_count_and_matching_apply_control():
    page = html("weboccult", f"""
    <div class="opening-box"><h3>Business Analyst</h3>
    <span>Location: India</span><span>Number of Vacancies: 3</span>
    <button onclick="form.value = 'Business Analyst';">Apply Now</button>
    <div class="opening-desc">{"Analyze business flows. " * 5}</div></div>""")
    assert cards.extract(page, "weboccult")[0].title == "Business Analyst"
    assert not cards.extract(page.replace("Vacancies: 3", "Vacancies: 0"), "weboccult")
    assert not cards.extract(page.replace("'Business Analyst'", "'Developer'"), "weboccult")


def test_employer_card_never_publishes_mail_or_script_links():
    pixel = html("pixelcrayons", """<li><h3>UI Designer</h3>
      <p>Design · Noida · Design user experiences.</p>
      <a href="mailto:test@pixelcrayons.com?subject=Application%3A%20UI%20Designer">Apply for this role</a></li>""")
    truck = html("trucksuvidha", """<div class="Profile"><h2>Intern Developer</h2>
      <div class="location">3</div><div class="location">Ghaziabad</div>
      <a id="cphContent_rptJobOpening_lnkApply_1" href="javascript:__doPostBack('x')">Apply Now</a></div>""")
    for slug, source in [("pixelcrayons", pixel), ("trucksuvidha", truck)]:
        role, = cards.extract(source, slug)
        assert role.url.startswith(cards.TARGETS[slug][1] + "#:~:text=")
        assert not cards.extract(source.replace("Apply", "Closed"), slug)
