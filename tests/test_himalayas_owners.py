"""A later general feed import must not remove reviewed company mappings."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
import sqlite3

import pytest

from jobfinder import employer_jobs
from jobfinder.discover import base, extra_registry

GUID = "https://himalayas.app/companies/hcltech/jobs/software-engineer"
SOURCE = "himalayas:hcltech"
POST = base.JobPosting(source="himalayas", title="Software Engineer", company="HCLTech",
                       url=GUID + "?utm_source=api", board_posting_id=GUID)
BOARD = extra_registry.Board("himalayas", "hcltech", "HCLTech")


@pytest.mark.parametrize("source", ["himalayas", SOURCE])
def test_reviewed_labels_survive_either_catalog_source(source, monkeypatch, tmp_path):
    db = tmp_path / "jobs.db"
    monkeypatch.setattr(employer_jobs.config, "DB_PATH", db)
    monkeypatch.setattr(employer_jobs.config, "ROOT", tmp_path)
    registry = {"HCLTech": {"targets": [SOURCE]}, "HCL Technologies": {"targets": [SOURCE]}}
    monkeypatch.setattr(employer_jobs, "_review", lambda base: registry)
    monkeypatch.setattr(extra_registry, "load", lambda: [BOARD])
    posting = replace(POST, source=source)
    stamp = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("""CREATE TABLE market_catalog(id INTEGER PRIMARY KEY, source, company, title,
                     url, location, fingerprint, first_seen, last_seen, posted_at, delisted_at,
                     source_expires_at)""")
        conn.execute("INSERT INTO market_catalog VALUES(NULL,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
                     (posting.source, posting.company, posting.title, posting.url, "India",
                      posting.fingerprint, stamp, stamp))
        conn.commit()
    _, cards, counts = employer_jobs._index()
    assert counts == {"HCLTech": 1, "HCL Technologies": 1}
    assert len(cards) == 1 and cards[0][0]["source"] == source
    monkeypatch.setattr(extra_registry, "load", lambda: [])
    assert employer_jobs._index()[2] == {"HCLTech": 1}


@pytest.mark.parametrize("change", [dict(source="himalayas:someone"), dict(source="other"),
                                    dict(company="HCL Technologies"), dict(fingerprint="unrelated"),
                                    dict(url=GUID + "/apply"), dict(url=GUID.replace("hcltech", "other"))])
def test_mismatched_feed_identity_does_not_gain_tenant_labels(change):
    row = dict(source=POST.source, company=POST.company, title=POST.title, url=GUID,
               fingerprint=POST.fingerprint) | change
    assert not employer_jobs._himalayas_owner_key(row, row["url"], {SOURCE: "HCLTech"})
