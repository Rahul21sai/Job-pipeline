"""KPIT cards and fragment-based public links, without network access."""
from unittest.mock import AsyncMock

import pytest

from jobfinder import watch
from jobfinder.discover import kpit_careers as kpit
from jobfinder.discover.base import canonical_job_url

SLUG = "kpit-tech"
NAME, URL = kpit.TARGETS[SLUG]
PREFIX = "https://talentojo.kpit.com/tojo/app/job-apply/#/Career%20Portal/"


def card(ident="85887", title="Systems Engineer"):
    return f"""<div class="job-list-div"><div class="f-col job-div">
    <div class="search_job_box grid_view_search">
    <div class="search_left_data"><h3>{title}</h3><div class="small_breadcum">
    <span class="job-loaction">Bangalore,Pune</span><span class="job-time"> Full Time</span>
    <span class="job-exp"> Exp 5-12 years</span></div></div><p class="skills-txt">Systems</p>
    <div class="search_data_right_btn">
    <a class="job-apply talentojo-button" id="apply-job-kpit" href="{PREFIX}{ident}">Apply</a>
    </div></div></div></div>"""


def parse(text):
    return kpit.extract(text, URL, NAME, SLUG)


def test_distinct_identifiers_and_location():
    jobs = parse(card() + card() + card("85344"))
    assert len({canonical_job_url(j.url) for j in jobs}) == len({j.fingerprint for j in jobs}) == 2
    job = jobs[0]
    assert job.url == PREFIX + "85887" and job.board_posting_id == "85887"
    assert job.location == "Bangalore, Pune" and job.employment_type == "Full Time"
    assert job.description == "Exp 5-12 years\nSystems"
    assert job.source == "static:kpit-tech" and job.company == NAME
    assert not parse(card() + card(title="Conflicting Engineer"))


@pytest.mark.parametrize("modifier", [
    '<div hidden>', '<template>', '<div aria-hidden="true">', '<div class="d-none">',
    '<div style="display: none;">', '<div disabled>', '<div aria-disabled="true">',
])
def test_hidden_and_disabled_ancestors(modifier):
    assert not parse(modifier + card())
    assert not parse(card().replace("<a ", modifier + "<a "))


@pytest.mark.parametrize("original,changed", [
    ("Systems Engineer", "Systems Engineer (Closed)"), ("Apply</a>", "Expired</a>"),
    ("talentojo.kpit.com", "talentojo.kpit.com.fake"), ("https://", "http://"),
    ("/85887", "/85887?utm_source=abc"), ("Career%20Portal", "Internal"),
    ('href="', 'href="other" href="'), ("job-list-div", "sidebar"),
    ("job-loaction", "other"), ("apply-job-kpit", "other"), ("<a ", "<a disabled "),
])
def test_unrelated_and_inactive_rows(original, changed):
    assert not parse(card().replace(original, changed))


def test_approved_source_and_single_fetch(monkeypatch):
    read = AsyncMock(return_value=card())
    factory = AsyncMock(return_value=read)
    monkeypatch.setattr(kpit.enterprise_cards, "_reader", factory)
    monkeypatch.setattr(kpit.config, "hosted", lambda: False)
    for args in ((URL, NAME, "other"), (URL, "Other", SLUG), (URL + "extra", NAME, SLUG)):
        assert not kpit.extract(card(), *args)
        with pytest.raises(watch.WatchError):
            kpit.jobs(*args)
    assert len(kpit.jobs(URL, NAME, SLUG)) == 1
    monkeypatch.setattr(kpit.config, "hosted", lambda: True)
    with pytest.raises(watch.WatchError):
        kpit.jobs(URL, NAME, SLUG)
    factory.assert_awaited_once_with(URL)
    read.assert_awaited_once_with(URL)
