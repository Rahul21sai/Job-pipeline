"""Employer IDs must survive discovery, refreshes and upgrades of a populated DB."""

from dataclasses import replace

import pytest

from jobfinder import store
from jobfinder.discover import ats_boards, internal_boards
from jobfinder.discover.base import JobPosting, canonical_job_url, dedupe, posting_url_alias


def amazon(number, slug="sde-i", **changes):
    fields = dict(
        source="amazon",
        company="Amazon",
        title="SDE I",
        location="Hyderabad",
        url=f"https://www.amazon.jobs/en/jobs/{number}/{slug}",
    )
    fields.update(changes)
    return JobPosting(**fields)


def old(conn, job, fingerprint=None):
    return conn.execute(
        """INSERT INTO jobs(fingerprint,identity_url,source,company,title,
        location,url,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,'2025-01-01','2025-01-02')""",
        (
            fingerprint or job.legacy_fingerprint,
            posting_url_alias(job.url),
            job.source,
            job.company,
            job.title,
            job.location,
            job.url,
        ),
    ).lastrowid


def test_simultaneous_amazon_job_paths_go_to_separate_rows_and_gate_lookups(tmp_path, monkeypatch):
    ids = ("10580008", "10580013")
    records = [
        dict(title="SDE I", location="Hyderabad", job_path=f"/en/jobs/{i}/sde-i") for i in ids
    ]
    monkeypatch.setattr(internal_boards, "_json", lambda _: {"jobs": records})
    a, b = internal_boards.amazon("SDE I", "Hyderabad")
    assert (a.req_id, b.req_id) == ids
    assert len(dedupe([a, b])) == 2
    with store.session(tmp_path / "db") as db:
        first, second = [store.upsert_job(db, j)[0] for j in (a, b)]
        assert first != second
        renamed = amazon(ids[0], slug="new-title?utm_source=email", title="Developer I")
        assert store.upsert_job(db, renamed) == (first, False)
        assert (
            db.execute("SELECT id FROM jobs WHERE fingerprint=?", (a.fingerprint,)).fetchone()[0]
            == first
        )
        assert (
            db.execute("SELECT id FROM jobs WHERE fingerprint=?", (b.fingerprint,)).fetchone()[0]
            == second
        )


@pytest.mark.parametrize("reverse", [False, True])
def test_only_matching_historical_url_promotes_and_keeps_application_fk(tmp_path, reverse):
    a, b = amazon("10580008"), amazon("10580013")
    with store.session(tmp_path / "db") as db:
        orig = old(db, a)
        app = store.record_application(db, company="Amazon", role="SDE I", job_id=orig)
        for job in (b, a) if reverse else (a, b):
            store.upsert_job(db, job)
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2
        assert (
            db.execute("SELECT job_id FROM applications WHERE id=?", (app,)).fetchone()[0] == orig
        )
        assert store.get_job(db, orig)["fingerprint"] == a.fingerprint
        assert store.get_job(db, orig)["first_seen"] == "2025-01-01"


def test_ambiguous_historical_rows_are_both_preserved(tmp_path):
    job = amazon("1000")
    with store.session(tmp_path / "db") as db:
        origins = [old(db, job, k) for k in ("old1", "old2")]
        jid, fresh = store.upsert_job(db, job)
        assert fresh and jid not in origins
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 3
        assert [row["id"] for row in store.list_jobs(db)] == [jid]


def test_unidentified_aggregator_does_not_clobber_prior_amazon_url(tmp_path):
    a = amazon("10580008")
    loose = replace(a, source="adzuna", url="https://example.com/redirect")
    with store.session(tmp_path / "db") as db:
        orig = old(db, a)
        other, fresh = store.upsert_job(db, loose)
        assert fresh and orig != other and store.get_job(db, orig)["url"] == a.url
        assert store.upsert_job(db, a) == (orig, False)


def test_verified_portal_url_identifies_aggregator_or_manual_link():
    job = amazon("123456")
    syndicated = amazon(
        "123456",
        source="manual",
        url="https://amazon.jobs/de/jobs/123456/arbitrary?utm_source=email",
    )
    assert len(dedupe([job, syndicated])) == 1
    assert job.fingerprint == syndicated.fingerprint
    assert canonical_job_url("https://EXAMPLE.org/job?job_id=11&utm_source=test#apply") == (
        "https://example.org/job?job_id=11"
    )
    assert canonical_job_url("https://example.org/jobs") == ""


def test_greenhouse_payload_ids_on_vanity_domains_are_board_scoped(monkeypatch):
    monkeypatch.setattr(
        ats_boards,
        "_json",
        lambda _: {
            "jobs": [
                dict(id=i, title="SWE", absolute_url=f"https://example.org/opportunities?jid={i}")
                for i in range(2, 4)
            ]
        },
    )
    a, b = ats_boards.greenhouse("one")
    c, _ = ats_boards.greenhouse("two")
    assert len({a.fingerprint, b.fingerprint, c.fingerprint}) == 3
    assert len(dedupe([a, b, c])) == 3


def test_migration_backfills_legacy_url_alias_from_an_actual_old_database(tmp_path):
    import sqlite3
    from .test_store import LEGACY_SCHEMA

    path = tmp_path / "legacy.db"
    a = amazon("10580008")
    with sqlite3.connect(path) as db:
        db.executescript(LEGACY_SCHEMA)
        db.execute(
            """INSERT INTO jobs (fingerprint,source,company,title,location,url,
            first_seen,last_seen) VALUES (?,?,?,?,?,?,'2025-01-01','2025-01-02')""",
            (a.legacy_fingerprint, a.source, a.company, a.title, a.location, a.url),
        )
    with store.session(path) as db:
        assert store.upsert_job(db, replace(a, title="Software Engineer I")) == (1, False)
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_authoritative_job_survives_a_richer_syndicated_echo(tmp_path):
    original = amazon("10580013")
    copy = replace(original, source="rss", title="Reposted role", description="Long ad")
    assert dedupe([original, copy]) == [original] == dedupe([copy, original])
    with store.session(tmp_path / "db") as db:
        jid, _ = store.upsert_job(db, original)
        assert store.upsert_job(db, copy) == (jid, False)
        assert store.get_job(db, jid)["source"] == "amazon"


def test_conflicting_explicit_ids_on_one_shared_link_do_not_merge():
    a = JobPosting(
        "greenhouse:acme",
        "Acme",
        "SWE",
        url="https://boards.greenhouse.io/acme/jobs/1",
        board_posting_id="1",
    )
    b = replace(a, board_posting_id="2")
    assert a.fingerprint != b.fingerprint
    assert canonical_job_url("https://example.org/jobs#/role/2") != canonical_job_url(
        "https://example.org/jobs#/role/3"
    )
