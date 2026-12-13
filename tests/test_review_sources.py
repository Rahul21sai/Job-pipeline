import csv
from datetime import datetime, timezone
import io
import json
import sqlite3

import pytest

from jobfinder import config, leads, store
from jobfinder.discover import review_sources as pilot
from jobfinder.profile import Profile


NOW = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
SAMPLE = {
    "company": "Increff",
    "title": "Backend Engineer",
    "location": "Bengaluru, India",
    "official_url": "https://increff.zohorecruit.com/jobs/Careers/1000000/Backend?source=CareerSite",
    "source_seen_at": "2026-12-13T11:30:00+05:30",
    "posting_id": "1000000",
    "requirements": "Minimum 1 year of software development experience.",
}


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.delenv("JF_HOSTED", raising=False)
    monkeypatch.setattr(config, "ELIGIBILITY", {"years_experience_start": "2023-01-01"})
    monkeypatch.setattr(
        pilot,
        "load_profile",
        lambda: Profile(
            locations=["Bengaluru", "India", "Remote"], years_experience_start="2023-01-01"
        ),
    )
    return tmp_path / "ledger.db"


def data(*rows):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=pilot.HEADER.split(","))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


def test_readonly_preview_and_offline_replay_across_providers(db):
    records = data(
        SAMPLE,
        dict(
            SAMPLE,
            company="Metaplore Solutions",
            official_url="https://metaplore.keka.com/careers/jobdetails/1000000",
            location="Remote, US only",
        ),
        dict(
            SAMPLE,
            company="Proximity Works",
            official_url="https://apply.workable.com/prox-works/j/AABB1234/",
            posting_id="AABB1234",
            requirements="",
            application_url="https://apply.workable.com/prox-works/j/AABB1234/apply",
        ),
        dict(
            SAMPLE, source_seen_at="2026-12-10", official_url=SAMPLE["official_url"].split("?")[0]
        ),
    )
    preview = pilot.review(records, db, now=NOW)
    assert not db.exists()
    assert preview["counts"] == dict(new=3, known=0, duplicate=1, held=0)
    assert preview["new_passing_profile_only"] == 1
    assert preview["records"][0]["profile_check"] == "eligible"
    assert preview["records"][1]["profile_check"] == "rejected"
    assert preview["records"][2]["profile_check"] == "needs_eyeball"
    assert preview["records"][3]["retained_row"] == 2
    assert preview["records"][0]["url"] == SAMPLE["official_url"].split("?")[0]
    assert preview["added"] == 0
    assert pilot.review(records, db, now=NOW, commit=True)["added"] == 3
    assert pilot.review(records, db, now=NOW, commit=True)["added"] == 0
    before = db.read_bytes()
    assert pilot.review(records, db, now=NOW)["counts"]["known"] == 3
    assert db.read_bytes() == before
    with store.session(db) as conn:
        assert conn.execute("SELECT count(*) FROM private_opening_evidence").fetchone()[0] == 3
        assert (
            conn.execute("SELECT count(*) FROM research_signals WHERE reviewed=0").fetchone()[0]
            == 3
        )
        assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM applications").fetchone()[0] == 0


@pytest.mark.parametrize(
    "change",
    [
        {"company": "Imaginary Ltd"},
        {"location": ""},
        {"posting_id": "500000"},
        {"source_seen_at": "2099-01-01"},
        {"source_seen_at": "2025-04-04T10:45:34"},
        {"official_url": "http://increff.zohorecruit.com/jobs/Careers/1000000"},
        {"official_url": "https://increff.zohorecruit.com.example/jobs/Careers/1000000"},
        {"official_url": "https://increff.zohorecruit.com@foo.example/jobs/Careers/1000000"},
        {"official_url": "https://increff.zohorecruit.com/jobs/Careers"},
        {"official_url": "https://increff.zohorecruit.com/jobs/Careers/1000000/%2e%2e"},
        {"official_url": "https://increff.zohorecruit.com/jobs/Careers/1000000?redirect=bad"},
        {"official_url": "https://increff.zohorecruit.com/jobs/Careers/1000000#other"},
        {"application_url": "https://auxoai.zohorecruit.com/jobs/Careers/1000000"},
        {"application_url": "https://increff.zohorecruit.com/jobs/Careers/1000001"},
        {"requirements": "Email somebody@example.org"},
        {"title": "=cmd"},
    ],
)
def test_hold_unverified_rows_without_displaying_raw_input(db, change):
    report = pilot.review(data(dict(SAMPLE, **change)), db, now=NOW)
    assert report["counts"]["held"] == 1
    assert set(report["records"][0]) == {"status", "row", "reason"}
    assert "somebody@" not in json.dumps(report)


def test_conflicting_sightings_held_but_separate_ids_survive(db):
    records = data(
        SAMPLE,
        dict(SAMPLE, title="Java Developer"),
        dict(
            SAMPLE, posting_id="", official_url=SAMPLE["official_url"].replace("1000000", "1000001")
        ),
        dict(
            SAMPLE, posting_id="", official_url=SAMPLE["official_url"].replace("1000000", "1000002")
        ),
    )
    report = pilot.review(records, db, now=NOW, commit=True)
    assert report["counts"] == dict(held=2, new=2, known=0, duplicate=0)
    assert report["added"] == 2


def test_cross_source_corroboration_and_mismatch(db):
    with store.session(db) as conn:
        leads.import_batch(conn, data(SAMPLE))
    same_id = dict(SAMPLE, official_url=SAMPLE["official_url"].replace("Backend", "New-Slug"))
    assert pilot.review(data(same_id), db, now=NOW)["counts"]["known"] == 1
    changed = dict(same_id, title="Another role")
    assert pilot.review(data(changed), db, now=NOW)["counts"]["held"] == 1


def test_cli_list_and_preview_then_commit(db, capsys):
    assert pilot.main(["--list"]) == 0
    assert len(json.loads(capsys.readouterr().out)) >= 10
    assert pilot.main(["--template"]) == 0
    assert capsys.readouterr().out.strip() == pilot.HEADER
    f = db.with_suffix(".csv")
    f.write_bytes(data(dict(SAMPLE, source_seen_at="2023-01-01", requirements="")))
    assert pilot.main([str(f), "--db", str(db)]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "preview"
    assert not db.exists()
    assert pilot.main([str(f), "--db", str(db), "--commit"]) == 0
    assert json.loads(capsys.readouterr().out)["added"] == 1


def test_wrong_schema_or_large_batch_cannot_write(db, monkeypatch):
    for raw in (b"name,token\nFaulty,raw", data(*[SAMPLE] * 501), b"x" * 4_000_001):
        with pytest.raises(ValueError):
            pilot.review(raw, db, now=NOW, commit=True)
        assert not db.exists()
    monkeypatch.setenv("JF_HOSTED", "1")
    with pytest.raises(ValueError):
        pilot.review(data(SAMPLE), db, now=NOW, commit=True)
    assert not db.exists()


def test_existing_catalog_url_counts_without_import(db):
    with store.session(db) as conn:
        conn.execute(
            """INSERT INTO market_catalog
                        (fingerprint, source, company, title, url, first_seen, last_seen)
                        VALUES ('demo', 'manual', ?, ?, ?, '2026-01-01', '2026-01-02')""",
            (SAMPLE["company"], SAMPLE["title"], SAMPLE["official_url"]),
        )
    result = pilot.review(data(SAMPLE), db, now=NOW, commit=True)
    assert result["counts"]["known"] == 1
    assert result["added"] == 0
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM market_catalog").fetchone()[0] == 1


def test_earlier_sighting_and_timezones_are_compared_only_with_feed_times(db):
    with store.session(db) as conn:
        conn.execute(
            """INSERT INTO market_catalog
                        (fingerprint, source, company, title, url, first_seen, last_seen)
                        VALUES ('demo', 'manual', ?, ?, ?, ?, ?)""",
            (
                SAMPLE["company"],
                SAMPLE["title"],
                SAMPLE["official_url"],
                "2026-12-13T06:05:00+00:00",
                "2026-12-13T07:10:00+00:00",
            ),
        )
    report = pilot.review(data(SAMPLE), db, now=NOW)
    assert report["records"][0]["pilot_lead_seconds"] == 300
    late = pilot.review(data(dict(SAMPLE, source_seen_at="2026-12-13T06:07Z")), db, now=NOW)
    assert late["records"][0]["pilot_lead_seconds"] == -120
    undated = pilot.review(data(dict(SAMPLE, source_seen_at="2026-12-12")), db, now=NOW)
    assert "pilot_lead_seconds" not in undated["records"][0]


def test_research_review_does_not_transfer_to_a_new_role(db):
    with store.session(db) as conn:
        leads.prepare(conn)
        leads.add_signal(conn, kind="social", title="Possible opening", url=SAMPLE["official_url"])
        conn.execute("UPDATE research_signals SET reviewed=1")
    assert pilot.review(data(SAMPLE), db, now=NOW, commit=True)["counts"]["known"] == 1
    with store.session(db) as conn:
        assert conn.execute("SELECT reviewed FROM research_signals").fetchone()[0] == 1
        assert (
            conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE name='private_opening_evidence'"
            ).fetchone()[0]
            == 0
        )
