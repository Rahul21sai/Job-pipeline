"""Private intake runs wholly offline, retains URL collisions, and previews without writes."""

import csv
import hashlib
import io
import sqlite3
import stat
import warnings
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from jobfinder import config, leads, private_pack as pack, store


def csv_bytes(fields, *rows):
    stream = io.StringIO(newline="")
    w = csv.writer(stream)
    w.writerow(fields)
    w.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def companies(*names):
    return csv_bytes(["company", "source_ids"], *[(n, "B01") for n in names])


def roles(*roles):
    return csv_bytes(
        [
            "company",
            "title",
            "official_url",
            "posting_id",
            "location",
            "source_seen_at",
            "eligibility_review",
        ],
        *[
            ("Acme", title, url, pid, "Bengaluru", when, "Check the original posting")
            for title, url, pid, when in roles
        ],
    )


def archive(tmp, files):
    p = tmp / "pack.zip"
    with zipfile.ZipFile(p, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            z.writestr(name, data)
    return p


def test_preview_creates_no_database_or_directory(tmp_path):
    db = tmp_path / "nonexistent" / "tracker.db"
    z = archive(
        tmp_path,
        [
            (pack.BASE_COMPANIES, companies("Base")),
            (pack.WATCHLIST, companies("A", "B", "A")),
            ("contacts.csv", b"never imported"),
            ("../.env", b"ignore"),
        ],
    )
    r = pack.import_pack(z, db=db)
    assert r["mode"] == "preview" and r["companies"] == {"added": 2, "existing": 1, "skipped": 0}
    assert r["selected_files"] == [pack.WATCHLIST] and not db.parent.exists()


def test_preview_against_existing_db_and_commit_idempotently(tmp_path):
    db = tmp_path / "jobs.db"
    url = "https://example.com/jobs/1?utm_source=foo"
    z = archive(
        tmp_path,
        [
            (pack.BASE_COMPANIES, companies("A")),
            (pack.OPENINGS, roles(("SDE", url, "X", "2026-01-03T05:30:00+05:30"))),
        ],
    )
    assert pack.import_pack(z, db=db, commit=True)["opening_evidence"]["added"] == 1
    before = hashlib.sha256(db.read_bytes()).digest()
    assert pack.import_pack(z, db=db)["opening_evidence"]["existing"] == 1
    assert hashlib.sha256(db.read_bytes()).digest() == before
    assert pack.import_pack(z, db=db, commit=True)["companies"]["existing"] == 1
    with store.session(db) as c:
        s = c.execute("SELECT * FROM research_signals").fetchone()
        assert s["url"] == "https://example.com/jobs/1"
        assert pack.evidence_for(c, [s])[s["id"]][0]["source_seen_at"].startswith(
            "2026-01-03T00:00:00"
        )
        assert not c.execute("SELECT count(*) FROM jobs").fetchone()[0]
        assert not c.execute("SELECT count(*) FROM applications").fetchone()[0]


def test_distinct_role_ids_and_titles_survive_one_board_page(tmp_path, monkeypatch):
    db = tmp_path / "local.db"
    monkeypatch.setattr(config, "DB_PATH", db)
    url = "https://example.org/Career"
    z = archive(
        tmp_path,
        [
            (
                pack.OPENINGS,
                roles(
                    ("Software Engineer", url, "A", "2026-01-01"),
                    ("Software Engineer", url, "B", "2026-01-01"),
                    ("AI Engineer", url, "", "2026-01-01"),
                    ("AI Engineer", url, "", "2026-01-01"),
                ),
            )
        ],
    )
    prev = pack.import_pack(z, db=db)["opening_evidence"]
    assert prev["added"] == 3 and prev["existing"] == 1 and prev["shared_pages"] == 1
    assert prev["shared_page_csv_records"] == [[2, 3, 4, 5]]
    pack.import_pack(z, db=db, commit=True)
    app = FastAPI()
    app.include_router(leads.router)
    with TestClient(app) as c:
        signals = c.get("/api/research").json()["signals"]
        assert len(signals) == 1 and signals[0]["kind"] == "opening"
        assert {o["posting_id"] for o in signals[0]["openings"]} == {"A", "B", ""}
        assert len(signals[0]["openings"]) == 3 and "x.openings" in c.get("/leads").text


def test_new_observations_preserve_first_seen_and_independent_signal(tmp_path):
    db = tmp_path / "test.db"
    url = "https://example.org/jobs/123"
    with store.session(db) as c:
        leads.add_signal(c, kind="social", title="My note", url=url)
    for when in ("2026-03-05", "2026-03-01", "2026-03-06", "2026-03-01"):
        z = archive(tmp_path, [(pack.OPENINGS, roles(("Dev", url, "12", when)))])
        pack.import_pack(z, db=db, commit=True)
    with store.session(db) as c:
        s = c.execute("SELECT * FROM research_signals").fetchone()
        assert s["title"] == "My note" and s["kind"] == "social"
        evidence = pack.evidence_for(c, [s])[s["id"]]
        assert len(evidence) == 1 and evidence[0]["first_observed"] == "2026-03-01"
        assert evidence[0]["source_seen_at"] == "2026-03-06"


@pytest.mark.parametrize(
    "name", ["/companies.csv", "../companies.csv", "inner/Company_Watchlist.csv", "resume.pdf"]
)
def test_only_exact_flat_names_are_read(tmp_path, name):
    z = archive(tmp_path, [(name, companies("A"))])
    with pytest.raises(pack.PackError, match="root of the ZIP"):
        pack.import_pack(z, db=tmp_path / "db")


def test_duplicate_members_oversize_symlink_and_row_validation(tmp_path, monkeypatch):
    db = tmp_path / "db"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        z = archive(tmp_path, [(pack.BASE_COMPANIES, companies("A"))] * 2)
    with pytest.raises(pack.PackError, match="appears twice"):
        pack.import_pack(z, db=db)
    monkeypatch.setattr(pack, "MAX_MEMBER", 50)
    z = archive(tmp_path, [(pack.BASE_COMPANIES, b"X" * 50000)])
    with pytest.raises(pack.PackError, match="oversized"):
        pack.import_pack(z, db=db)
    info = zipfile.ZipInfo(pack.BASE_COMPANIES)
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    z = archive(tmp_path, [(info, b"private-file")])
    with pytest.raises(pack.PackError, match="Unsupported"):
        pack.import_pack(z, db=db)
    z = archive(tmp_path, [(pack.WATCHLIST, b"company,company\nA,B")])
    assert pack.main([str(z), "--db", str(db)]) == 2 and not db.exists()


def test_validation_skips_unsafe_rows_without_printing_values(tmp_path, capsys):
    url = "https://sensitive:password@example.com/jobs/1"
    data = roles(
        ("Sensitive title", url, "job", "2026-01-01"),
        ("Another private title", "https://example.org/jobs/2", "a", "undated"),
    )
    z = archive(tmp_path, [(pack.OPENINGS, data)])
    db = tmp_path / "db"
    assert pack.main([str(z), "--db", str(db)]) == 0
    report = capsys.readouterr().out
    assert '"skipped": 2' in report and "private title" not in report and "sensitive" not in report
    assert not db.exists()


def test_bad_opening_schema_rolls_back_valid_companies(tmp_path):
    db = tmp_path / "db"
    with store.session(db) as c:
        leads.prepare(c)
    z = archive(
        tmp_path,
        [(pack.BASE_COMPANIES, companies("Uncommitted")), (pack.OPENINGS, b"company,name\nA,B")],
    )
    with pytest.raises(pack.PackError, match="header"):
        pack.import_pack(z, db=db, commit=True)
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT count(*) FROM research_employers").fetchone()[0] == 0


def test_one_csv_ui_import_and_zip_use_same_opening_identity(tmp_path):
    db = tmp_path / "shared.db"
    url = "https://example.org/careers"
    payload = roles(("SDE I", url, "001", "2026-03-01"), ("AI engineer", url, "002", "2026-03-02"))
    with store.session(db) as conn:
        assert leads.import_batch(conn, payload)["added"] == 2
    zip_path = archive(tmp_path, [(pack.OPENINGS, payload)])
    assert pack.import_pack(zip_path, db=db)["opening_evidence"]["existing"] == 2
    assert pack.import_pack(zip_path, db=db)["opening_evidence"]["added"] == 0
