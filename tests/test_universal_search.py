"""Isolated checks for local cross-source lookup. Never opens the user's database."""
import csv
import json
import shutil
import sqlite3
from contextlib import closing

import pytest

from jobfinder import config, universal_search as search


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    original = config.ROOT
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(search.coverage, "status", lambda: {"targets": [
        dict(id="greenhouse:acme", state="jobs", company="Acme", jobs=2, india=1, checked_at="2026-12-10"),
        dict(id="lever:wrong", state="unsupported", company="Wrong company"),
    ]})
    monkeypatch.setattr(search.extra_registry, "load", lambda: [])
    monkeypatch.setattr(search.library.adzuna, "configured", lambda: False)
    monkeypatch.setattr(search.library.careerjet, "configured", lambda: False)
    (tmp_path / "private/company-review").mkdir(parents=True)
    (tmp_path / "data").mkdir()
    return original


def lines(file, *rows):
    path = config.ROOT / "private/company-review" / ("search-" + file + ".jsonl")
    path.write_text("malformed\n" + "\n".join(map(json.dumps, rows)), encoding="utf-8")


def create_jobs():
    with closing(sqlite3.connect(config.DB_PATH)) as db:
        for table in ("jobs", "market_catalog"):
            db.execute(f"""CREATE TABLE {table} (
                id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE, company TEXT DEFAULT 'Acme',
                title TEXT DEFAULT 'Software Engineer', location TEXT DEFAULT 'Bengaluru',
                description TEXT DEFAULT 'Build with Python.', source TEXT DEFAULT 'greenhouse:acme',
                url TEXT, identity_url TEXT, status TEXT DEFAULT 'new', delisted_at TEXT,
                source_expires_at INTEGER, last_seen TEXT DEFAULT '2026-12-14', fit_score INTEGER DEFAULT 20
            )""")
            db.execute(f"INSERT INTO {table}(fingerprint,url) VALUES('board:1','https://jobs.example.com/1')")
        db.execute("""INSERT INTO jobs(fingerprint,url,source,status,delisted_at,source_expires_at)
            VALUES ('board:old','https://jobs.example.com/2','lever:a','archived',NULL,NULL),
                   ('board:gone','https://jobs.example.com/3','ashby:a','new','2026-10-01',NULL),
                   ('historical:4','https://jobs.example.com/4','greenhouse:a','new',NULL,NULL),
                   ('board:5','https://jobs.example.com/5','workday:a','new',NULL,1),
                   ('personal','https://jobs.example.com/6','manual','new',NULL,NULL)""")
        db.execute("""INSERT INTO market_catalog(fingerprint,url,title)
            VALUES ('board:old','https://jobs.example.com/2','Archived duplicate'),
                   ('board:7','https://jobs.example.com/7','Designer')""")
        db.commit()


def test_all_supplied_registers_including_historical_material(workspace):
    shutil.copytree(workspace / "resources", config.ROOT / "resources")
    data = search.search()
    files = {"companies": "companies", "register": "resources", "materials": "source-materials",
             "workflows": "workflows", "historical": "historical-openings",
             "funding": "funding-signals", "checks": "board-checks"}
    for group, file in files.items():
        with (config.ROOT / "resources" / (file + ".csv")).open(encoding="utf-8-sig", newline="") as f:
            assert data["categories"][group] == sum(1 for _ in csv.DictReader(f)) > 0
    assert data["categories"]["portals"] > 0
    assert data["categories"]["boards"] == 1
    assert data["count"] == data["total"] == data["categories"]["all"]
    for kind in ("historical", "funding", "checks"):
        assert all(row["category"].startswith("Historical") for row in search.search(kind=kind)["items"])
    assert not config.DB_PATH.exists()


def test_company_result_opens_site_instead_of_repeating_search(workspace, monkeypatch):
    def directory(section):
        if section == "companies":
            yield search.library._item("Acme", "Website", "Review", "https://acme.example.org/",
                                       "Search all sources", "/search?q=Acme")
            yield search.library._item("Acme Labs", "Connected", "Connected", "https://labs.example.org/",
                                       "Source health", "/coverage?q=greenhouse%3Aacme")

    monkeypatch.setattr(search.library, "_items", directory)
    site, board = search.search("acme", "companies")["items"]
    assert site["url"] == "https://acme.example.org/" and not site["action"] and not site["href"]
    assert board["action"] == "Source health" and board["href"] == "/coverage?q=greenhouse%3Aacme"


def test_public_live_jobs_outrank_leads_without_resurrecting_saved_duplicates(workspace):
    create_jobs()
    raw = config.DB_PATH.read_bytes()
    (config.ROOT / "resources").mkdir()
    (config.ROOT / "resources/companies.csv").write_text(
        "company,lead_url,aliases,source_ids,source_categories,alternate_urls,review_flags,status,use\n"
        "Acme,https://acme.example.com/,WileCo,,careers_link,https://careers.acme.example.com/,,,\n")
    lead = dict(company="Acme", title="Python Developer", location="Bengaluru",
                url="https://jobs.example.com/8", source_url="https://acme.example.com/")
    lines("leads", lead, lead, {**lead, "url": "https://jobs.example.com/1?utm_source=sample"},
          {**lead, "url": "javascript:void(0)"})
    lines("pages", dict(company="Acme", title="Open roles", url="https://acme.example.com/",
                        text=("more " * 80) + "Python in Bengaluru. Apply now. test@example.com +12345678901"))
    data = search.search("  PYTHON   Bangalore ")
    assert [row["kind"] for row in data["items"]] == ["jobs", "jobs", "leads", "pages"]
    job, _, matched, page = data["items"]
    assert job["name"] == "Software Engineer" and "Bengaluru" in job["note"]
    assert job["href"].startswith("/jobs?view=all&job=") and job["url"].endswith("/1")
    assert "Unverified" in matched["category"] and matched["links"] == ["https://acme.example.com/"]
    assert "Python in Bengaluru" in page["note"] and "Page match" in page["category"]
    assert "test@example.com" not in json.dumps(data) and "12345678901" not in json.dumps(data)
    assert search.search("python Bangalore", "leads")["categories"] == data["categories"]
    assert search.search("WileCo", "jobs")["count"] == 2
    assert search.search("WileCo", "leads")["count"] == 1
    assert search.search("WileCo", "companies")["items"][0]["links"] == ["https://careers.acme.example.com/"]
    assert search.search("WileCo", "boards")["items"][0]["url"].endswith("/acme")
    assert search.search(kind="jobs")["total"] == 2
    assert raw == config.DB_PATH.read_bytes()


def test_safe_pagination_and_refresh(workspace):
    leads = [dict(title="Marker " + str(i), company="A", url="https://jobs.example.org/" + str(i))
             for i in range(68)]
    lines("leads", *leads)
    results = [search.search("marker", "leads", offset) for offset in (-1, 31, 99999)]
    assert [r["offset"] for r in results] == [0, 30, 60]
    assert [i["url"] for r in results for i in r["items"]] == [r["url"] for r in leads]
    lines("leads", leads[0])
    assert search.search("marker", "leads")["count"] == 1
    assert not search._Query("AI").rank("Mumbai")
    assert search._Query("AI").rank("Artificial Intelligence")
    assert search._Query("C++").rank("C++ developer")
    assert search._Query("C#").rank("C# engineer")
    for url in ("javascript:alert(1)", "http://localhost/", "https://10.0.0.1/", "https://host.local/",
                "https://user:pass@example.org/", "https://example.org/?api_key=secret", "file:///etc"):
        assert not search._url(url)


def test_employer_mirrors_require_stable_id_and_matching_company(workspace):
    create_jobs()
    uid = "15bf95f9-4589-42cf-b853-1f624aef77f2"
    with closing(sqlite3.connect(config.DB_PATH)) as db:
        db.executemany("INSERT INTO jobs(fingerprint,url,identity_url) VALUES(?,?,?)", [
            ("board:uuid", "https://jobs.ashbyhq.com/acme/" + uid, "board:ashbyid"),
            ("board:gh", "https://job-boards.greenhouse.io/acme/jobs/6137958004", "board:ghid"),
            ("board:w", "https://apply.workable.com/j/32D78E5190", "board:wid"),
        ])
        db.commit()
    same = dict(title="Software Engineer", company="Acme")
    lines("leads", dict(same, url="https://acme.example.com/careers/" + uid),
          dict(same, url="https://acme.example.com/careers/software-engineer-6137958004"),
          dict(same, url="https://apply.workable.com/acme/j/32D78E5190/"),
          dict(same, url="https://acme.example.com/careers/6137958005"),
          dict(same, url="https://acme.example.com/jobs/?gh_jid=6137958005"),
          dict(same, url="https://acme.example.com/careers/software-engineer"),
          dict(same, company="Other", url="https://other.example.com/careers/6137958004"))
    for _ in range(2):
        data = search.search("Software Engineer", "leads")
        assert data["count"] == 3
        assert [row["url"].split("/")[-1] for row in data["items"]] == [
            "6137958005", "software-engineer", "6137958004"]


def test_public_job_links_upgrade_only_recognized_greenhouse_mirrors(workspace):
    create_jobs()
    with closing(sqlite3.connect(config.DB_PATH)) as db:
        db.executemany("INSERT INTO jobs(fingerprint,company,url,source) VALUES(?,?,?,?)", [
            ("circle", "CircleCI", "http://www.circleci.com/careers/jobs/8420901002/?gh_jid=8420901002",
             "greenhouse:circleci"),
            ("square", "Squarespace", "http://www.squarespace.com/about/careers?gh_jid=1234567",
             "greenhouse:squarespace"),
            ("bogus", "Squarespace", "http://www.example.com/?gh_jid=1234567", "greenhouse:squarespace"),
        ])
        db.commit()
    data = search.search(kind="jobs")
    assert data["count"] == 4
    assert all(item["url"].startswith("https://") for item in data["items"])


def test_publisher_keys_attribution_and_live_cache_invalidation(workspace):
    create_jobs()
    channels = {"weworkremotely": "We Work Remotely", "remoteok": "Remote OK",
                "remotive": "Remotive", "jobsinblr": "Jobs in BLR"}
    assert search.search("remoteok", "jobs")["count"] == 0
    with closing(sqlite3.connect(config.DB_PATH)) as db:
        for key in channels:
            db.execute("INSERT INTO jobs(fingerprint,source,url) VALUES(?,?,?)",
                       (key, key + ":feed", "https://jobs.example.org/" + key))
        db.commit()
    for key, name in channels.items():
        result = search.search(key, "jobs")
        assert result["count"] == 1
        assert name in result["items"][0]["reference"]
        assert result["items"][0]["links"]
    assert search.search("we work remotely python", "jobs")["count"] == 1


def test_site_text_pagination_and_all_results_have_no_gaps(workspace):
    pages = [dict(company="Site", text="café " * 100 + "beryl", title="Page " + str(i),
                  url="https://www.example.org/" + str(i)) for i in range(35)]
    lines("pages", *pages)
    lines("leads", *(dict(company="Site", title="Beryl", url="https://jobs.example.org/" + str(i))
                     for i in range(31)))
    data = search.search("beryl", "pages", 30)
    assert data["count"] == 35
    assert [result["name"] for result in data["items"]] == ["Page " + str(i) for i in range(30, 35)]
    assert all("beryl" in result["note"] for result in data["items"])
    all_rows = [row for i in (0, 30, 60) for row in search.search("beryl", offset=i)["items"]]
    assert len(all_rows) == len({row["url"] for row in all_rows}) == 66


def test_local_only_and_invalid_group(workspace, monkeypatch):
    with pytest.raises(ValueError):
        search.search(kind="private")
    monkeypatch.setattr(config, "hosted", lambda: True)
    with pytest.raises(RuntimeError):
        search.search()
