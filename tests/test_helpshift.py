"""Strict employer attribution on a shared Workable account."""
from unittest.mock import patch

import pytest

from jobfinder.discover import extra_boards


def row(**changes):
    return {
        "shortcode": "ABC123", "title": "Platform Engineer",
        "url": "https://apply.workable.com/j/ABC123",
        "city": "Pune", "state": "Maharashtra", "country": "IN",
        "description": "<p>About the company</p><p>Helpshift - A Keywords Studio, bridges the gap.</p>",
        **changes,
    }


def fetch(*rows, tenant="keywords-intl1", company="Keywords Studios", name="Keywords Studios"):
    with patch.object(extra_boards, "_json", return_value={"name": name, "jobs": list(rows)}):
        job, = extra_boards.workable(tenant, company)
        return job


@pytest.mark.parametrize("record", [
    row(),
    row(description="About Us\nHelpshift - A Keywords Studio, bridges the gap."),
    row(description="Company Overview Helpshift is a Keywords Studios company and platform."),
])
def test_exact_pune_employer_statement_retains_parent_source(record):
    job = fetch(record)
    assert job.department == "Helpshift"
    assert job.company == "Keywords Studios" and job.source == "workable:keywords-intl1"
    assert job.location == "Pune, Maharashtra, India"


@pytest.mark.parametrize("changes", [
    {"city": "Mumbai"}, {"country": "US"}, {"state": ""}, {"title": "For Pooling - Engineer"},
    {"description": "We use Helpshift - A Keywords Studio, for support."},
    {"description": "About the company Helpshift - A Keywords Studio partner."},
    {"description": "", "department": "Helpshift"},
    {"description": "Our software uses Helpshift and Keywords Studios services."},
])
def test_workable_product_mentions_and_non_pune_roles_get_no_credit(changes):
    assert not fetch(row(**changes)).department


def test_different_tenant_employer_or_disagreeing_copy_prevents_attribution():
    assert not fetch(row(), tenant="other").department
    assert not fetch(row(), company="Other", name="Other").department
    assert not fetch(row(), name="KeywordsStudios").department
    assert not fetch(row(), row(city="Mumbai")).department
    assert not fetch(row(description="Other"), row()).department
    assert fetch(row(), row()).department == "Helpshift"
