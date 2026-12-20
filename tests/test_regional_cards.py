"""Synthetic cases for the reviewed public job lists."""
import pytest

from jobfinder.discover import static_jobs

URL = "https://jobs.atos.net/go/Jobs-in-India/3676501/"
LINK = "/job/Pune-Analyst/1234567/"


def table(href=LINK, title="Data Analyst", location="Pune, MH, IN, 412345"):
    anchor = f'<a class="jobTitle-link" href="{href}">{title}</a>'
    return (f'<tr class="data-row"><td>{anchor}{anchor}</td>'
            f'<td><span class="jobLocation">{location}<small>+8 more</small></span></td>'
            '<td><span class="jobDate">Dec 17, 2026</span></td></tr>')


def test_mobile_desktop_and_repeated_rows_yield_one_real_detail():
    jobs = static_jobs.extract(table() * 2 + table("/job/London-Analyst/2222222/", location="London, GB"),
                               URL, "Atos", "atos-in")
    assert len(jobs) == 2
    first, second = jobs
    assert (first.url, first.title) == ("https://jobs.atos.net" + LINK, "Data Analyst")
    assert (first.location, first.posted_at) == ("Pune, MH, India, 412345", "2026-12-17")
    assert first.source == "static:atos-in"
    assert second.location == "London, GB"


@pytest.mark.parametrize("href", [
    "https://other.test" + LINK, "//other.test" + LINK, "javascript:alert(1)",
    "/job/roles/", LINK + "?redirect=x", "/job/abc%2fdef/1234567/", "/job/a%2Eb/1234567/",
])
def test_detail_must_stay_on_the_reviewed_employer(href):
    assert not static_jobs.extract(table(href), URL, "Atos", "atos-in")


def test_no_fallback_when_identity_or_layout_is_wrong():
    assert not static_jobs.extract(table(), URL, "Atos Syntel", "atos-in")
    assert not static_jobs.extract(table().replace('data-row', 'index'), URL, "Atos", "atos-in")
    assert not static_jobs.extract(table(title="View jobs"), URL, "Atos", "atos-in")
    assert not static_jobs.extract(table().replace(LINK, "/job/B/12345678/", 1), URL, "Atos", "atos-in")


def test_hidden_expired_and_split_card_text():
    assert not static_jobs.extract(table().replace("<tr ", "<tr hidden "), URL, "Atos", "atos-in")
    assert not static_jobs.extract(table(title="Applications closed"), URL, "Atos", "atos-in")
    expired = table().replace("</tr>", "<td>Position filled</td></tr>")
    assert not static_jobs.extract(expired, URL, "Atos", "atos-in")
    job, = static_jobs.extract(table(title="Software <span>Delivery</span> Engineer"), URL, "Atos", "atos-in")
    assert job.title == "Software Delivery Engineer"


def test_sap_tiles_and_websites_with_a_path_prefix():
    tile = (f'<li class="job-tile"><a class="jobTitle-link" href="{LINK}">Java Engineer</a>'
            '<div id="job-1234567-desktop-section-location-value">Pune, IN</div></li>')
    job, = static_jobs.extract(tile, "https://careers.mastek.com/search/", "Mastek", "mastek")
    assert job.location == "Pune, India"
    assert job.posted_at == ""
    job, = static_jobs.extract(table("/ey" + LINK), "https://careers.ey.com/ey/search/", "EY", "ey-in")
    assert job.url == "https://careers.ey.com/ey" + LINK


def test_sites_use_card_specific_fields_and_keep_real_locations():
    movate = ('<div class="row sjb-list-row"><h4><a href="https://www.movate.com/jobs/java-engineer/">'
              '<span class="job-title">Java Engineer</span></a></h4><div class="job-location">Chennai</div>'
              '<a href="https://www.movate.com/jobs/more/">Read More</a></div>')
    job, = static_jobs.extract(movate, "https://www.movate.com/careers/", "Movate", "movate")
    assert (job.title, job.location, job.url) == ("Java Engineer", "Chennai", "https://www.movate.com/jobs/java-engineer/")
    dataart = ('<div class="VacancyCard"><a class="VacancyCard-Link" href="/vacancies/ml12345">'
               'ML Engineer</a><div class="VacancyCard-Cities"><span>India</span><span>Brazil</span>'
               '</div><div class="VacancyCard-Text">Models and data</div></div>')
    job, = static_jobs.extract(dataart, "https://www.dataart.team/vacancies", "DataArt", "dataart")
    assert job.location == "India; Brazil" and job.description == "Models and data"
    intellias = ('<a href="https://career.intellias.com/vacancy/dev-12345/" class="card_item">'
                 '<div class="card_title">Java Developer</div>'
                 '<div class="location"><span>United States</span></div></a>')
    job, = static_jobs.extract(intellias, "https://career.intellias.com/vacancies/location_india/",
                               "Intellias", "intellias")
    assert job.location == "United States"
    offer = ('<a href="/en/careers/job-offer/java-developer" class="card-link">'
             '<div class="offer-type">Permanent</div><div class="offer-location">Bengaluru</div>'
             '<h3 class="title-4">Java Developer</h3></a>')
    job, = static_jobs.extract(offer, "https://group.bnpparibas/en/careers/", "BNP Paribas", "bnp")
    assert (job.title, job.location, job.employment_type) == ("Java Developer", "Bengaluru", "Permanent")
