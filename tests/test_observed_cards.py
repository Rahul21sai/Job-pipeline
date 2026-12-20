"""Synthetic fixtures for reviewed public card layouts. No network or live data."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from jobfinder.discover import observed_cards as cards


WISH = """<a href="https://www.wishfin.com/career-detail/python-developer">
<div class="job-card"><h3>Python Developer</h3><p><svg><title>Pin</title></svg>Noida</p></div></a>"""
PEPPER = """<a href="/open-roles/forward-deployed-engineer" aria-label="View Forward Deployed Engineer">
<article><h2>Forward Deployed Engineer</h2><span class="whitespace-nowrap">Onsite</span>
<span class="whitespace-nowrap">Bengaluru</span><span class="whitespace-nowrap">3-5 yrs</span></article></a>"""
UID = "11111111-1111-1111-1111-111111111111"
AGORA = f"""<li data-job-id="{UID}" data-job-title="AI Engineer"
data-job-locations='["Bengaluru, India","Tokyo"]'><a data-link-variant="card-title"
href="https://ats.rippling.com/agora/jobs/{UID}">AI Engineer<span class="tw:sr-only">opens in new tab</span>
</a></li>"""
DICE = """<li class="vacancies-item"><a class="vacancies-info" href="https://diceus.com/web-engineer/">
<span class="vacancies-title">Web Engineer</span><span class="vacancies-date">{date}</span></a>
<a href="https://diceus.com/web-engineer/">View details</a>
<a href="https://diceus.com/web-engineer/#contact-us">Apply for this job</a></li>"""
ZET = """<div class="job-listing" data-department="Zetwerk Corporate" data-location="Bangalore">
<h3 class="job-title">Program Manager</h3><p class="job-location">Bangalore</p>
<a href="https://zetwerk.sensehq.com/careers/jobs/55555">Apply Now</a></div>"""
SCALER = """<a href="/careers/program-manager"><p class="opening__blocks__desc">Posted 5 days ago</p>
<h3 class="opening__blocks__heading">Program Manager</h3>
<p class="opening__blocks__desc">Marketing - Bengaluru - Full time</p></a>"""


def parse(company, html):
    url = next(url for url, name in cards._PAGES.items() if name == company)
    return cards.extract(html, url, company, company.lower().replace(" ", ""))


@pytest.mark.parametrize("company, html, title, location", [
    ("Wishfin", WISH, "Python Developer", "Noida"),
    ("Pepper Square", PEPPER, "Forward Deployed Engineer", "Bengaluru"),
    ("Agora", AGORA, "AI Engineer", "Bengaluru, India; Tokyo"),
])
def test_individual_cards(company, html, title, location):
    job, = parse(company, html * 2)
    assert (job.company, job.title, job.location) == (company, title, location)
    assert job.url.startswith("https://")
    assert job.url in html or job.url == "https://www.peppersquare.com/open-roles/forward-deployed-engineer"
    assert job.source == "static:" + company.lower().replace(" ", "")
    assert job.board_posting_id and not job.posted_at


@pytest.mark.parametrize("company, html", [
    ("Wishfin", WISH.replace("python-developer", "")),
    ("Wishfin", WISH.replace("Python Developer", "Java Developer")),
    ("Wishfin", WISH.replace("wishfin.com", "wishfin.com.example")),
    ("Wishfin", WISH.replace("</a>", "") + WISH),
    ("Wishfin", WISH + WISH.replace("Noida", "Tokyo")),
    ("Wishfin", "<template>" + WISH + "</template>"),
    ("Wishfin", '<div style="display:none">' + WISH + "</div>"),
    ("Pepper Square", PEPPER.replace("View Forward", "View Another")),
    ("Pepper Square", PEPPER.replace("<article>", "<article>Applications closed")),
    ("Pepper Square", PEPPER.replace("/open-roles/", "/open-roles/../")),
    ("Agora", AGORA.replace("agora/jobs", "other/jobs")),
    ("Agora", AGORA.replace(UID, "0" * 36, 1)),
    ("Agora", AGORA.replace("AI Engineer", "Another role", 1)),
    ("Agora", AGORA.replace('["Bengaluru, India","Tokyo"]', "null")),
    ("Zetwerk", ZET.replace("Zetwerk Corporate", "Another Private Limited")),
    ("Zetwerk", ZET.replace("Bangalore", "Mumbai", 1)),
    ("Scaler", SCALER.replace("5 days", "10 months")),
])
def test_conflicting_stale_or_incomplete_cards_do_not_match(company, html):
    assert not parse(company, html)


def test_source_is_bound_to_employer_and_exact_index_path():
    assert not cards.extract(WISH, "https://www.wishfin.com/career-list", "Other", "wishfin")
    assert not cards.extract(WISH, "https://www.wishfin.com/", "Wishfin", "wishfin")


def test_diceus_requires_recent_date_and_matching_details_and_application():
    today = datetime.now(timezone.utc).date()

    def dated(days):
        return DICE.format(date=(today - timedelta(days=days)).strftime("%d/%m/%Y"))

    job, = parse("Diceus", dated(3))
    assert job.posted_at == (today - timedelta(days=3)).isoformat()
    assert job.url == "https://diceus.com/web-engineer/" and not job.location
    for html in (dated(-1), dated(31), dated(0).replace("web-engineer/#", "other/#")):
        assert not parse("Diceus", html)


@pytest.mark.parametrize("company, html", [("Zetwerk", ZET), ("Scaler", SCALER)])
def test_unreliable_boards_require_a_current_detail_read(tmp_path, company, html):
    job, = parse(company, html)
    assert not cards.eligible([job], tmp_path)
    for hours in (48, 0):
        stamp = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        row = dict(url=job.url, state="Read", checked_at=stamp)
        (tmp_path / "detail-log.jsonl").write_text(json.dumps(row), encoding="utf8")
        assert cards.eligible([job], tmp_path) == ([] if hours else [job])


def test_newest_check_controls_and_negative_detail_verdict_blocks(tmp_path):
    job, = parse("Agora", AGORA)
    log = tmp_path / "detail-log.jsonl"
    verdicts = tmp_path / "detail-verdicts.jsonl"
    assert cards.eligible([job], tmp_path) == [job]
    for state in ("Restricted", "Gone", "Unavailable", "Redirect", "Read"):
        with log.open("a", encoding="utf8") as f:
            print(json.dumps(dict(url=job.url, state=state)), file=f)
        assert cards.eligible([job], tmp_path) == ([job] if state == "Read" else [])
    valid = dict(company=job.company, title=job.title, url=job.url)
    for evidence in (None, valid | dict(title="Another role"), valid | dict(valid_through="2020-01-01"), valid):
        verdicts.write_text(json.dumps(dict(url=job.url, job=evidence)), encoding="utf8")
        assert cards.eligible([job], tmp_path) == ([job] if evidence == valid else [])
