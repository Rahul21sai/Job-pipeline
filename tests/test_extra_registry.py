"""Exercise explicit additional sources in the hourly and selected discovery paths."""
import json
import sqlite3

import pytest

from jobfinder import collection, config, coverage, source_status
from jobfinder.discover import (JobPosting, ats_boards, base, extra_boards, extra_registry,
                                static_jobs, workday)


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch, unconfigured_discovery):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "HIMALAYAS_ENABLED", False)
    (config.DATA_DIR / "targets").mkdir(parents=True)


def configure(*entries):
    path = config.DATA_DIR / "targets/extra_boards.json"
    path.write_text(json.dumps(entries), encoding="utf8")


def board(provider, slug, **fields):
    return dict(provider=provider, slug=slug, company="Example", evidence="https://example.org/careers") | fields


def test_registry_excludes_guesswork_duplicates_and_untrusted_paths(monkeypatch):
    monkeypatch.setattr(config, "ASHBY_BOARDS", ["Demo"])
    monkeypatch.setattr(workday, "SEEDS", [("acme", "wd5", "External", "Acme")])
    configure(board("ashby", "demo"), board("workday", "Acme", shard="wd12", site="Site"),
              board("lever", "a/../other"), board("workday", "test", shard="wd2.bad", site="Main"),
              board("recruitee", "new", evidence=""), board("unexpected", "new"),
              board("static", "bad", url="https://name:pass@example.org/jobs"),
              board("workable", "Case_Sensitive"), board("workable", "case_sensitive"))
    assert [b.key for b in extra_registry.load()] == ["workable:Case_Sensitive"]
    monkeypatch.setenv("JF_HOSTED", "1")
    assert extra_registry.load() == []


def job(provider, slug, company, code="123"):
    return JobPosting(f"{provider}:{slug}", company, "Software Engineer", "Bengaluru",
                      f"https://example.org/{provider}/{slug}/{code}", board_posting_id=code)


def test_hourly_inventory_and_ingestion_share_verified_sources(monkeypatch):
    configure(board("workday", "north", shard="wd3", site="Career_Site"),
              board("greenhouse", "fancy", company="Display Name"),
              board("static", "city", url="https://example.org/jobs"),
              *(board(provider, "acme") for provider in extra_boards.PLATFORMS))
    calls = []

    def workday_jobs(tenant, shard, site, company, place, *, configured_board):
        calls.append((tenant, shard, site, configured_board))
        return [job("workday", tenant, company)]

    def adapter(kind):
        def fetch(slug, company):
            if kind == "smartrecruiters":
                raise extra_boards.SearchError(ValueError("HTTP 429"), [job(kind, slug, company)])
            return [job(kind, slug, company)]
        return fetch

    monkeypatch.setattr(workday, "jobs", workday_jobs)
    monkeypatch.setattr(ats_boards, "greenhouse", adapter("greenhouse"))
    monkeypatch.setattr(extra_boards, "adapter", adapter)
    monkeypatch.setattr(static_jobs, "jobs", lambda url, name, slug: [job("static", slug, name)])
    expected = 3 + len(extra_boards.PLATFORMS)
    assert source_status.employer_count() == len(coverage.status()["targets"]) == expected + 4
    assert not config.DB_PATH.exists()
    result = collection.collect("boards", "", "")
    assert result.state == "partial" and result.added == result.received == expected
    assert calls and set(calls) == {("north", "wd3", "Career_Site", True)}
    report = coverage.status()
    assert report["ingested"] and report["unique"] == expected
    rows = {r["id"]: r for r in report["targets"]}
    assert rows["greenhouse:fancy"]["company"] == "Display Name"
    assert rows["workday:north"]["jobs"] == rows["static:city"]["india"] == 1
    assert rows["smartrecruiters:acme"]["state"] == "partial"
    assert rows["smartrecruiters:acme"]["jobs"] == 1
    assert coverage.main(["--target", "workable:acme"]) == 0
    with sqlite3.connect(config.DB_PATH) as conn:
        assert conn.execute("SELECT count(*) FROM jobs WHERE eligibility IS NOT NULL").fetchone() == (expected,)
        assert conn.execute("SELECT count(*) FROM market_catalog").fetchone() == (expected,)


def test_failed_hourly_ingestion_never_advertises_a_fresh_scan(monkeypatch):
    from jobfinder import store
    configure(board("lever", "retry"))
    monkeypatch.setattr(ats_boards, "lever", lambda slug, name: [job("lever", slug, name)])
    coverage._publish({"finished_at": "older"})

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(store, "save_discovered_job", fail)
    with pytest.raises(sqlite3.OperationalError):
        collection.collect("boards", "", "")
    assert coverage.status()["finished_at"] == "older"
    assert not coverage.running()


@pytest.mark.parametrize("provider,url", [
    ("workable", "https://apply.workable.com/Example/j/123/"),
    ("smartrecruiters", "https://jobs.smartrecruiters.com/Example/123-engineer"),
])
def test_partner_alias_cannot_replace_direct_record(provider, url):
    listing = job(provider, "Example", "Example")
    listing.url = url
    copy = job("static", "external", "Example", "secondary")
    copy.url, copy.description = url, "Longer details"
    assert listing.fingerprint.startswith("board:")
    assert listing.fingerprint == copy.fingerprint
    assert base.dedupe([copy, listing]) == [listing]
    assert listing.fingerprint != job(provider, "Other", "Example").fingerprint
    assert listing.fingerprint != job(provider, "Example", "Example", "124").fingerprint
    assert not base.employer_identity("", "https://apply.workable.com/j/123/")
