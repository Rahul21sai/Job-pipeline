"""Read only the employer's own listing page."""
import pytest

from jobfinder import watch
from jobfinder.discover import verified_tenants as vt


URL = "https://in.linkedin.com/jobs/view/cloud-engineer-at-searce-inc-1234567890"
PAGE = ('<title>Searce | AI Outcome Engineering</title><h2>open positions</h2>'
        '<article><div><h3>Cloud Engineer</h3><p>General | Pune, India</p></div>'
        f'<a aria-label="Apply to Cloud Engineer" href="{URL}?refId=remove"></a></article>')


def test_only_employer_requested(monkeypatch):
    requests = []

    async def reader(origin):
        async def read(url):
            requests.append(url)
            return PAGE
        return read

    monkeypatch.setattr(vt.enterprise_cards, "_reader", reader)
    monkeypatch.setattr(vt.config, "hosted", lambda: False)
    monkeypatch.setattr(vt.static_jobs, "_check_details", lambda jobs, base: jobs)
    company, url = vt.TARGETS["searce"]
    job, = vt.jobs(url, company, "searce")
    assert job.url == URL and job.location == "Pune, India"
    assert job.board_posting_id == "1234567890"
    with pytest.raises(watch.WatchError):
        vt.jobs(URL, company, "searce")
    assert requests == [url]


@pytest.mark.parametrize("old,new", [
    ("-at-searce-inc-", "-at-unrelated-inc-"), ("linkedin.com/", "linkedin.com.example/"),
    ("Apply to Cloud", "Apply to Other"), ("<article>", "<article hidden>"),
    ("open positions", "closed positions"), ("Pune, India", ""),
])
def test_rejects_unverified_cards(old, new):
    assert not vt.extract(PAGE.replace(old, new), "searce")


def test_conflicting_ids():
    assert not vt.extract(PAGE + PAGE.replace("Pune", "Mumbai"), "searce")
