"""Reviewed employer labels must be supported by the exact source and posting."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from jobfinder import config, employer_jobs as jobs


ZOOM = "https://zoom.wd5.myworkdayjobs.com/zoom/job/Tokyo/Sales-Executive_R16484"
JAVA = "https://himalayas.app/companies/description-ciklum/jobs/senior-java-engineer-6087185151"
NET = "https://himalayas.app/companies/description-ciklum/jobs/senior-net-engineer-6232718441"
ILINK = "https://www.ilink-digital.com/careers/jobs/technical-architect"


@pytest.mark.parametrize("label,domain,source", [
    ("CSS Corp", "https://www.csscorp.com", "static:movate"),
    ("Instabase", "https://www.instabase.com/careers", "greenhouse:superapp"),
    ("Atos SE", "https://www.atos.net", "static:atos-in"),
    ("Oracle", "https://www.oracle.com", "himalayas:oracle-corporation"),
    ("Mindtree", "https://www.mindtree.com", "static:ltm-in"),
    ("Coforge (formerly NIIT Tech spin/related)", "https://www.coforge.com", "greenhouse:encora10"),
    ("Boston Consulting Group (BCG) – Technology Services", "https://www.bcg.com", "static:bcg-technology"),
    ("Cognizant Technology Solutions (Services)", "https://www.cognizant.com", "himalayas:cognizant"),
    ("CredAvenue", "https://www.go-yubi.com/careers", "zoho-in:go-yubi"),
    ("Quizizz", "https://quizizz.com", "lever:Wayground"),
    ("Sendinblue", "https://www.sendinblue.com", "lever:brevo"),
    ("ConvertKit", "https://convertkit.com", "ashby:kit"),
    ("Herjavec Group", "https://www.herjavecgroup.com", "lever:cyderes"),
    ("LogMeIn", "https://www.logmein.com", "workday:goto"),
    ("Zeta Suite", "https://careers.zeta.tech", "lever:zeta"),
    ("HCL Technologies", "https://www.hcltech.com", "himalayas:hcltech"),
    ("Reliance Jio", "https://careers.jio.com", "static:jio"),
    ("EarlySalary", "https://fibe.in/careers", "static:fibe-software-engineer"),
    ("EarlySalary", "https://fibe.in/careers", "static:fibe-qa-lead-automation-and-manual-testing"),
])
def test_renamed_boards_require_the_reviewed_seed_and_active_tenant(label, domain, source):
    from tools.reconcile_sources import reconcile

    row = dict(company=label, lead_url=domain, alternate_urls="", review_flags="", source_categories="careers_link")
    target = dict(company="Current employer", id=source, state="jobs", jobs=1, india=0, checked_at="")
    assert next(reconcile([row], [], [target]))["targets"] == [source]
    assert not next(reconcile([dict(row, lead_url=domain + "/other")], [], [target]))["targets"]
    assert not next(reconcile([row], [], [dict(target, state="unsupported")]))["targets"]


def test_regional_board_needs_an_explicit_home_country():
    registry = {"Altimetrik": {"targets": ["static:altimetrik"]},
                "Altimetrik India": {"url": "https://www.altimetrik.com"}}
    row = dict(company="Altimetrik", source="static:altimetrik", location="Chennai, TN, India, 600113")
    assert jobs._regional_owner(row, registry) == "Altimetrik India"
    for other in ("", "Remote", "Pune", "Indianapolis, IN", "Outside India", "India, US"):
        assert jobs._regional_owner(dict(row, location=other), registry) is None


@pytest.fixture
def registry():
    return {name: dict(company=name, url=url, targets=["workday:zoom"] if name == "Zoom" else [])
            for name, url in [
                ("Zoom", "https://careers.zoom.us"),
                ("Zoom Video", "https://zoom.us"),
                ("Ciklum", "https://www.ciklum.com"),
                ("iLink Digital", "https://www.ilink-digital.com"),
                ("Ilink Systems", "https://www.ilink-systems.com")]}


def test_reviewed_labels_preserve_cards_and_require_current_receipts(tmp_path, monkeypatch, registry):
    db = tmp_path / "data/jobfinder.db"
    db.parent.mkdir()
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", db)
    base = tmp_path / "private/company-review"
    base.mkdir(parents=True)
    (base / "companies.jsonl").write_text("\n".join(map(json.dumps, registry.values())), encoding="utf8")
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    receipt = dict(company="iLink Digital", employer_labels=["iLink Digital"], evidence="JobPosting",
                   checked_at=stamp, url=ILINK, source_url="https://www.ilink-digital.com/careers",
                   title="Technical Architect", location="Bellevue, WA")
    proof = base / "verified-jobs.jsonl"
    proof.write_text(json.dumps(receipt), encoding="utf8")
    rows = [
        ("workday:zoom", "Zoom", "Sales Executive", ZOOM, "Tokyo"),
        ("himalayas", "Description Ciklum", "Senior Java Engineer", JAVA + "?utm_source=api", "India"),
        ("himalayas", "Description Ciklum", "Senior Java Engineer", JAVA, "India"),
        ("himalayas", "Description Ciklum", "Senior .NET Engineer", NET, "India"),
        ("page:verified", "iLink Digital", "Technical Architect", ILINK, "Bellevue, WA"),
    ]
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("""CREATE TABLE market_catalog(id INTEGER PRIMARY KEY, source, company, title,
                        url, location, fingerprint, first_seen, last_seen, posted_at, delisted_at, source_expires_at)""")
        conn.executemany("INSERT INTO market_catalog VALUES(NULL,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
                         [(*row, str(i), stamp, stamp) for i, row in enumerate(rows)])
        conn.commit()
    _, cards, counts = jobs._index()
    assert len(cards) == 4
    assert counts == {"Zoom": 1, "Zoom Video": 1, "Ciklum": 2, "iLink Digital": 1, "Ilink Systems": 1}
    assert [(job["company"], job["location"]) for job, owners in cards if "Ilink Systems" in owners] == [
        ("iLink Digital", "Bellevue, WA")]
    assert all(job["company"] == "Description Ciklum" for job, owners in cards if "Ciklum" in owners)
    for change in [dict(checked_at=(now - timedelta(hours=25)).isoformat()), dict(title="Architect"),
                   dict(employer_labels=["Other"]), dict(source_url="https://www.ilink-digital.com/other"),
                   dict(evidence="Role and application control")]:
        proof.write_text(json.dumps(receipt | change), encoding="utf8")
        assert jobs._index()[2]["Ilink Systems"] == 0


@pytest.mark.parametrize("source, company, title, url", [
    ("workday:zoominfo", "Zoom", "Sales Executive", ZOOM),
    ("workday:zoom", "ZoomInfo", "Sales Executive", ZOOM),
    ("workday:zoom", "Zoom", "Sales Executive", ZOOM.replace("/zoom/", "/other/")),
    ("workday:zoom", "Zoom", "Sales Executive", ZOOM.replace("zoom.wd5", "other.wd5")),
    ("workday:zoom", "Zoom", "Sales Executive", ZOOM.removesuffix("_R16484")),
    ("himalayas", "Description Ciklum", "Senior .NET Engineer", JAVA),
    ("himalayas", "Description Ciklum", "Senior Java Engineer", JAVA + "1"),
    ("himalayas", "Ciklum Client", "Senior Java Engineer", JAVA),
    ("page:verified", "Description Ciklum", "Senior Java Engineer", JAVA),
    ("page:verified", "iLink Digital", "Technical Architect", ILINK),
])
def test_unrelated_or_reused_postings_are_excluded(registry, source, company, title, url):
    row = dict(source=source, company=company, title=title)
    assert jobs._reviewed_owner(row, url, registry, None) is None


@pytest.mark.parametrize("name, change", [
    ("Zoom", dict(targets=[])), ("Zoom", dict(review_flags="unverified")),
    ("Zoom Video", dict(url="https://other.example")), ("Zoom Video", dict(review_flags="ambiguous")),
])
def test_reassigned_or_flagged_registry_blocks_alias(registry, name, change):
    registry[name].update(change)
    assert jobs._reviewed_owner(dict(source="workday:zoom", company="Zoom"), ZOOM, registry, None) is None
