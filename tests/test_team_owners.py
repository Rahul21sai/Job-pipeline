"""Do not count an entire board for a single product or department."""
from contextlib import closing

import pytest

from jobfinder import employer_jobs, store
from jobfinder.discover import ats_boards


@pytest.mark.parametrize("source,role,dept,expected", [
    ("lever:paytm", "Associate", "Product", {"Paytm (Product side)"}),
    ("lever:paytm", "Product Manager", "Sales", set()),
    ("lever:meesho", "Developer", "Tech", {"Meesho Tech"}),
    ("lever:meesho", "Tech Writer", "Tech Support", set()),
    ("greenhouse:okta", "Senior Engineer (Auth0)", "", {"Auth0"}),
    ("greenhouse:okta", "Engineer (Auth01)", "", set()),
    ("workday:cisco", "Solutions Engineer – Splunk Security (Bangalore)", "", {"Splunk"}),
    ("workday:cisco", "Engineer - Python, Splunk- Telecom Product", "", set()),
    ("workday:salesforce", "Technical Architect — Tableau Next", "", {"Tableau", "Tableau Software"}),
    ("workday:salesforce", "Sales Manager", "", set()),
])
def test_team_requires_parent_posting_and_supplied_domain(source, role, dept, expected):
    parent, prefix, _, _, seed, labels = employer_jobs._TEAMS[source]
    registry = {label: dict(url=seed) for label in labels}
    registry[parent] = dict(targets=[source])
    row = dict(source=source, company=parent, title=role, department=dept, url=prefix + "123")
    assert employer_jobs._team_owners(row, registry) == expected
    for changed in (dict(company="Another"), dict(source="workday:other"), dict(url="https://other.org/job/1")):
        assert not employer_jobs._team_owners(dict(row, **changed), registry)
    for label in labels:
        registry[label]["url"] += "/other"
    assert not employer_jobs._team_owners(row, registry)


@pytest.mark.parametrize("source,role", [
    ("oracle:eeho", "Consulting Senior Practice Director"),
    ("oracle:iaaviz", "Lead Functional Consultant, Public Sector"),
    ("workday:salesforce", "Manager Technical Consulting"),
])
def test_narrow_service_labels_only_follow_specific_job_function(source, role):
    rules = employer_jobs._SERVICE_TEAMS
    parent, prefix, _, _, seed, labels = rules[source]
    registry = {label: dict(url=seed) for label in labels}
    registry[parent] = dict(targets=[source])
    row = dict(source=source, company=parent, title=role, url=prefix + "123")
    assert employer_jobs._team_owners(row, registry, rules) == set(labels)
    assert not employer_jobs._team_owners(dict(row, title="Platform Engineer"), registry, rules)


def test_department_follows_latest_native_posting(tmp_path):
    with closing(store.connect(tmp_path / "catalog.db")) as conn:
        for department in ("Product", "Sales", None, ["Tech"]):
            raw = dict(id="123", text="Engineer", categories={"department": department},
                       hostedUrl="https://jobs.lever.co/paytm/123")
            post, = ats_boards.lever("paytm", "Paytm", get_json=lambda _: [raw])
            store.save_market_catalog(conn, [post], personal_fingerprints=set())
            rows = conn.execute("SELECT department FROM market_catalog").fetchall()
            assert len(rows) == 1
            assert rows[0][0] == (department if isinstance(department, str) else "")
