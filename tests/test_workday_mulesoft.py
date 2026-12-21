"""Keep Salesforce's existing board and the reviewed MuleSoft career site separate."""
import json

import pytest

from jobfinder.discover import extra_registry, workday


def board(**changes):
    return extra_registry._board({
        "provider": "workday", "slug": "salesforce", "shard": "wd12",
        "site": "Mulesoft_Careersite", "company": "MuleSoft",
        "evidence": "https://salesforce.wd12.myworkdayjobs.com/robots.txt", **changes,
    })


def test_mulesoft_site_cannot_replace_ordinary_salesforce_postings(monkeypatch):
    def post(url, body):
        assert url.startswith("https://salesforce.wd12.myworkdayjobs.com/wday/cxs/salesforce/")
        return json.dumps({"total": 1, "jobPostings": [{"externalPath": "/job/UK/Engineer_JR123",
                                                        "title": "Engineer", "bulletFields": ["JR123"]}]})

    monkeypatch.setattr(workday, "_post", post)
    general, = board(site="External_Career_Site", company="Salesforce").fetch()
    scoped, = board().fetch()
    assert scoped.source == "workday:salesforce.mulesoft" and scoped.company == "MuleSoft"
    assert general.source == "workday:salesforce" and scoped.fingerprint != general.fingerprint
    assert workday.detail_url(scoped).endswith("/salesforce/Mulesoft_Careersite/job/UK/Engineer_JR123")
    scoped.url = general.url
    assert not workday.detail_url(scoped)


@pytest.mark.parametrize("settings", [
    {"site": "External_Career_Site"}, {"company": "Salesforce"}, {"shard": "wd5"},
    {"site": "Other"}, {"site": "mulesoft_careersite"}, {"slug": "Salesforce"},
    {"additional_sites": ["External_Career_Site"]},
])
def test_reject_unreviewed_pairings(settings):
    assert board(**settings) is None
