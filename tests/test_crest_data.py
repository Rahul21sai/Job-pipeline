"""Crest Data detail pages must still contain a matching application."""
import pytest

from jobfinder.discover.static_jobs import extract


@pytest.mark.parametrize("key,role,city", [
    ("forward-deployment-engineer", "AI Forward Deployed Engineer (FDE)", "Remote"),
    ("sse-tl-fullstack-developer", "SSE Fullstack Developer", "Ahmedabad/Pune"),
])
def test_crest_data_live_form_and_reviewed_position(key, role, city):
    url = f"https://www.crestdata.ai/jobs/{key}/"
    source = (url, "Crest Data Systems", "crestdata-" + key)
    page = f"""<title>Careers - Crest Data</title><link rel="canonical" href="{url}">
          <h1>{role}</h1><h2>{city}</h2>
          <p>No. Of Positions : 1 Location : {city} Experience : 4+ years {"Build software. " * 10}</p>
          <h2>Apply now</h2><form action="/jobs/{key}/#wpcf7-f123-p456" method="post"></form>"""
    job, = extract(page, *source)
    assert (job.title, job.location, job.url) == (role, city, url)
    assert not extract(page, url, "Other", source[2])
    assert not extract(page, url, source[1], "other")
    for before, after in [("Positions : 1", "Positions : 0"), ("Apply now", "Closed"),
                          ("Experience :", "Position closed. Experience :"), (role, "Other role"),
                          ("crestdata.ai", "other.example"), ("#wpcf7-", "#other-")]:
        assert not extract(page.replace(before, after), *source)
