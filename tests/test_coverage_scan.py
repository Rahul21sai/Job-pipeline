"""Per-employer health, public-only ingestion, and cross-process reservation semantics."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest
import requests

from jobfinder import config, coverage, resource_feeds, workbench
from jobfinder.discover import JobPosting, ats_boards, internal_boards, unstop, workday


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch, unconfigured_discovery):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(config, "HIMALAYAS_ENABLED", False)
    monkeypatch.setattr(config, "GREENHOUSE_BOARDS", ["example", "example"])


def posting(key="1", location="Bengaluru"):
    return JobPosting("greenhouse:example", "Example", "Software Engineer", location,
                      f"https://job-boards.greenhouse.io/example/jobs/{key}", board_posting_id=key)


def by_id(data):
    return {row["id"]: row for row in data["targets"] + data["feeds"]}


def test_source_health_uses_openings_geography_for_cities_and_remote_restrictions():
    from jobfinder import employer_jobs

    places = ["Patna, Bihar", "Thane, Maharashtra", "Ghaziabad, Uttar Pradesh",
              "Remote - India", "Remote except India", "Indianapolis", "Remote - APAC"]
    audit = coverage._Audit({}, {"example": "Example"})
    audit.observe("example", [posting(str(i), city) for i, city in enumerate(places, 1)], None)
    row = audit.report()["feeds"][0]
    assert row["jobs"] == len(places)
    assert row["india"] == sum(map(employer_jobs._in_india, places)) == 4


def test_no_probe_or_db_on_read_even_after_corrupt_report(monkeypatch):
    monkeypatch.setattr(ats_boards, "greenhouse", lambda _: pytest.fail("unexpected network"))
    assert not coverage.status()["running"]
    assert not config.DB_PATH.exists()
    assert not coverage._path().exists()
    coverage._path().parent.mkdir()
    coverage._path().write_text("{", encoding="utf8")
    rows = coverage.status()["targets"]
    assert len(rows) == 5 and all(r["state"] == "unchecked" for r in rows)
    assert not config.DB_PATH.exists()


def test_scan_scores_and_imports_once_without_paid_sources_or_delivery(monkeypatch):
    monkeypatch.setattr(ats_boards, "greenhouse", lambda token: [
        posting(), posting(), posting("2", "Indianapolis"), posting("3", "Remote - India")])
    monkeypatch.setattr(coverage.discover.adzuna, "configured", lambda: pytest.fail("private feed"))
    result = coverage.scan()
    assert result["ingested"] and not coverage.running()
    assert result["unique"] == result["new"] == 3
    assert coverage.scan()["new"] == 0
    rows = by_id(coverage.status())
    board = rows["greenhouse:example"]
    assert board["state"] == "jobs" and board["jobs"] == 3 and board["india"] == 2
    assert rows["amazon"]["state"] == "empty"
    assert board["checked_at"] and len(result["feeds"]) == 2
    with sqlite3.connect(config.DB_PATH) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE eligibility IS NOT NULL AND fit_score IS NOT NULL"
        ).fetchone()[0] == 3
    monkeypatch.setattr(config, "GREENHOUSE_BOARDS", ["another"])
    rows = by_id(coverage.status())
    assert "greenhouse:example" not in rows and rows["greenhouse:another"]["state"] == "unchecked"


def test_partial_keeps_valid_records_and_hides_exceptions(monkeypatch):
    def green(_):
        raise ats_boards.UnsupportedBoard("Board retired.")

    def amazon(q):
        if q == "software engineer":
            raise requests.Timeout("https://secret.invalid/?key=NEVER")
        return [posting(), posting()]

    def work(*a, **k):
        raise workday.SearchError(ValueError("HTTP 429 NEVER"), [posting()])

    monkeypatch.setattr(ats_boards, "greenhouse", green)
    monkeypatch.setattr(internal_boards, "amazon", amazon)
    monkeypatch.setattr(internal_boards, "apple", lambda _: [None, JobPosting("x", "x", "x")])
    monkeypatch.setattr(workday, "SEEDS", [("demo", "wd3", "site", "Test")])
    monkeypatch.setattr(workday, "jobs", work)
    monkeypatch.setattr(resource_feeds, "feeds", lambda: [("test", "Test", lambda: [posting()])])
    result = coverage.scan(audit_only=True)
    rows = by_id(result)
    assert rows["greenhouse:example"]["state"] == "unsupported"
    assert rows["amazon"]["state"] == "partial" and rows["amazon"]["jobs"] == 1
    assert rows["workday:demo"]["state"] == "partial" and rows["workday:demo"]["jobs"] == 1
    assert "429" in rows["workday:demo"]["detail"]
    assert rows["apple"]["state"] == "failed" and rows["test"]["jobs"] == 1
    assert result["unique"] == 1 and result["new"] == 0 and not result["ingested"]
    assert "NEVER" not in json.dumps(coverage.status())
    with sqlite3.connect(config.DB_PATH) as conn:
        assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


def test_legacy_sweep_updates_same_report_without_double_fetch(monkeypatch):
    calls = []
    monkeypatch.setattr(ats_boards, "greenhouse", lambda token: calls.append(token) or [posting()])
    monkeypatch.setattr(unstop, "search", lambda q: calls.append(q) or [posting()])
    postings, _ = coverage.legacy_sources(None, config)
    assert len(postings) == 3 and sorted(calls) == ["ai engineer", "example", "software engineer"]
    rows = by_id(coverage.status())
    assert rows["greenhouse:example"]["jobs"] == rows["unstop:ai engineer"]["jobs"] == 1


def test_shared_scan_reservation_and_stale_recovery(monkeypatch):
    monkeypatch.setattr(ats_boards, "greenhouse", lambda _: [])
    run = workbench.reserve_scan()
    assert run and coverage.running()
    with pytest.raises(coverage.Busy):
        coverage.scan()
    workbench.finish_scan(run, "failed", 0, 0, 0, 1)
    workbench.reserve_scan(datetime.now(timezone.utc) - timedelta(hours=3))
    assert not coverage.running()
    assert coverage.scan()["finished_at"] and not coverage.running()


def test_failed_write_releases_slot_and_preserves_previous_report(monkeypatch):
    monkeypatch.setattr(ats_boards, "greenhouse", lambda _: [])
    previous = coverage.scan()
    def fail(_):
        raise OSError("write failed")
    monkeypatch.setattr(coverage, "_publish", fail)
    with pytest.raises(OSError):
        coverage.scan()
    assert not coverage.running()
    assert coverage.status()["finished_at"] == previous["finished_at"]


def test_hosted_cannot_access_local_report(monkeypatch):
    monkeypatch.setenv("JF_HOSTED", "1")
    assert coverage.status()["targets"] == []
    with pytest.raises(RuntimeError, match="local"):
        coverage.scan()
    assert not config.DB_PATH.exists()


def test_retired_boards_are_visible_without_counting_a_network_failure(monkeypatch):
    def retired(_):
        raise ats_boards.UnsupportedBoard("Board retired.")

    monkeypatch.setattr(ats_boards, "greenhouse", retired)
    _, notes = coverage.legacy_sources(None, config)
    assert "greenhouse:example skipped: Board retired." in notes
    assert not any(" failed:" in n for n in notes)
    assert by_id(coverage.status())["greenhouse:example"]["state"] == "unsupported"
    coverage.scan()
    with sqlite3.connect(config.DB_PATH) as conn:
        assert conn.execute("SELECT scan_state, failures FROM workbench_runs").fetchone() == ("ok", 0)


def test_selected_refresh_keeps_other_checks_and_full_sweep_time(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(ats_boards, "greenhouse", lambda token: calls.append(token) or [posting()])
    original = coverage.scan()
    original["finished_at"] = "2000-01-01T00:00:00+00:00"
    coverage._publish(original)
    monkeypatch.setattr(config, "GREENHOUSE_BOARDS", ["example", "new", "other"])
    monkeypatch.setattr(resource_feeds, "feeds", lambda: pytest.fail("no feed for a selected refresh"))
    assert coverage.main(["--target", "greenhouse:new", "--target", "greenhouse:new",
                          "--target", "greenhouse:other"]) == 0
    assert "Last full scan time unchanged" in capsys.readouterr().out
    assert sorted(calls) == ["example", "new", "other"]
    saved = coverage._read()
    assert saved["finished_at"] == original["finished_at"] and saved["feeds"] == original["feeds"]
    assert by_id(saved)["greenhouse:example"] == by_id(original)["greenhouse:example"]
    assert saved["last_refresh"]["targets"] == ["greenhouse:new", "greenhouse:other"]
    assert by_id(saved)["greenhouse:new"]["jobs"] == 1
    with sqlite3.connect(config.DB_PATH) as conn:
        assert conn.execute("SELECT scan_state FROM workbench_runs ORDER BY id DESC").fetchone() == ("targeted",)


def test_selected_refresh_rejects_non_inventory_and_inactive_sources(monkeypatch):
    monkeypatch.setattr(coverage.board_registry, "board_info", lambda *_: ("Example", "Retired"))
    monkeypatch.setattr(ats_boards, "greenhouse", lambda _: pytest.fail("must not make a request"))
    for key in ("greenhouse:example", "greenhouse:no-such-board", "https://example.com", "unstop"):
        with pytest.raises(ValueError):
            coverage.scan(targets=[key])
    assert not config.DB_PATH.exists()


def test_icims_listing_suffix_is_not_an_index_page():
    def usable(link):
        job = posting()
        job.url = link
        return coverage._usable(job)

    host = "https://careers-apac-atlassian.icims.com"
    assert usable(host + "/jobs/27768/account-associate%2c-trello-%28renewals%29/job")
    assert not usable(host + "/jobs")
    assert not usable(host + "/job")
    assert not usable(host + "/jobs/new/listing/job")
    assert not usable("https://example.net/jobs/27768/listing/job")
