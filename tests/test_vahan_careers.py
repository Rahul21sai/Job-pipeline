"""Offline fixtures for Vahan's role index and separate application forms."""
from unittest.mock import AsyncMock

import pytest

from jobfinder.discover import vahan_careers as source

BASE = "https://www.vahan.ai/careers/"
URL = BASE + "lead-human-data/"
ROW = """<div class="job-row">
  <p class="job-title">Lead - Human Data</p>
  <p class="job-loc">Bengaluru, Karnataka · Full-time</p>
  <a class="job-apply" href="/careers/lead-human-data/">Apply</a>
</div>"""
HEAD = f'<title>Vahan — Careers</title><link rel="canonical" href="{BASE}">'
DETAIL = f"""<title>Vahan — Lead - Human Data</title><link rel="canonical" href="{URL}">
<body><h1 class="jr-title">Lead - Human Data.</h1>
<p class="jr-meta">Operations · Bengaluru, Karnataka, India</p><span class="jr-pill">Full-time</span>
<div class="jr-body">Build our human data business.</div>
<form id="apply" data-role="Lead - Human Data" data-slug="lead-human-data">
<input name="email" type="email"><input name="resumeUrl" type="url">
<button type="submit"><span>Submit Application</span></button></form></body>"""


def install(monkeypatch, *responses):
    read = AsyncMock(side_effect=responses)
    monkeypatch.setattr(source.config, "hosted", lambda: False)
    monkeypatch.setattr(source.enterprise_cards, "_reader", AsyncMock(return_value=read))
    return read


def test_index_and_form_must_agree(monkeypatch):
    read = install(monkeypatch, HEAD + ROW + ROW, DETAIL)
    job, = source.jobs(BASE, "Vahan.ai", "vahan-ai")
    assert [call.args for call in read.await_args_list] == [(BASE,), (URL,)]
    assert (job.source, job.company, job.title) == ("static:vahan-ai", "Vahan.ai", "Lead - Human Data")
    assert job.url == URL and job.board_posting_id == "lead-human-data"
    assert job.location == "Bengaluru, Karnataka, India" and job.employment_type == "Full-time"
    assert job.description == "Build our human data business." and not job.posted_at


@pytest.mark.parametrize("row", [
    ROW.replace("/careers/", "//elsewhere.example/careers/"), ROW.replace('href="', 'href="../'),
    ROW.replace('data/"', 'data/?track=x"'), ROW.replace(">Apply", ">Closed"),
    "<div hidden>" + ROW + "</div>", ROW + ROW.replace("Bengaluru", "Delhi"),
])
def test_malformed_index_rows_never_create_a_read(row):
    assert not source._cards(HEAD + row)


@pytest.mark.parametrize("detail", [
    DETAIL.replace("Vahan —", "Other —"), DETAIL.replace('rel="canonical"', 'rel="other"'),
    DETAIL.replace('data-slug="lead-human-data"', 'data-slug="other-job"'),
    DETAIL.replace('data-role="Lead', 'data-role="Associate'),
    DETAIL.replace("Bengaluru", "Delhi"), DETAIL.replace("Full-time", "Part-time"),
    DETAIL.replace("<body>", "<body>Applications closed"),
    DETAIL.replace("<form", "<form hidden"), DETAIL.replace("<button", "<button disabled"),
    DETAIL.replace("resumeUrl", "website"), DETAIL.replace("Submit Application", "Subscribe"),
])
def test_detail_cannot_override_the_employer_card(detail):
    key, card = next(iter(source._cards(HEAD + ROW).items()))
    assert source._detail(detail, key, card) is None


def test_gone_detail_does_not_suppress_another_live_role(monkeypatch):
    other = ROW.replace("lead-human-data", "other-job")
    install(monkeypatch, HEAD + other + ROW, source.watch.WatchError("Unexpected HTTP status 410."), DETAIL)
    job, = source.jobs(BASE, "Vahan.ai", "vahan-ai")
    assert job.url == URL


def test_only_reviewed_local_site(monkeypatch):
    read = install(monkeypatch)
    with pytest.raises(source.watch.WatchError):
        source.jobs(BASE, "Other", "vahan-ai")
    monkeypatch.setattr(source.config, "hosted", lambda: True)
    with pytest.raises(source.watch.WatchError):
        source.jobs(BASE, "Vahan.ai", "vahan-ai")
    read.assert_not_awaited()
