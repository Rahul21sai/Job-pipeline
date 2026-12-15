"""Source health counts from synthetic receipts, without opening a jobs database."""
import sqlite3

import pytest

from jobfinder import collection, config, coverage_ui, coverage_web, employer_jobs, source_watch


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / "private").mkdir()
    registry = {
        "One": {"category": "careers_link"},
        "Two": {"category": "organization_link"},
        "Three": {"category": "careers_link", "state": "Connected"},
        "Four": {"category": "board_link"},
    }
    jobs = [
        ({"last_seen": "2026-12-15T10:00:00+00:00"}, {"One", "Two"}),
        ({"last_seen": "2026-12-15T11:00:00+00:00"}, {"One"}),
        ({"last_seen": "2026-12-15T12:00:00+00:00"}, set()),
    ]
    monkeypatch.setattr(employer_jobs, "snapshot", lambda: (registry, jobs, {"One": 2, "Two": 1}))
    return tmp_path / "private/company-search-coverage.csv"


def test_original_groups_and_career_subset(snapshot):
    snapshot.write_text("company,coverage\nOne,Connected\nTwo,Potential openings\n"
                        "Three,Access limited\nFour,Page indexed\n", encoding="utf-8-sig")
    data = coverage_web._company_matches()
    assert [(r["group"], r["matched"], r["unmatched"]) for r in data["all"]] == [
        ("Total", 2, 2), ("Connected", 1, 0), ("Searchable pages", 1, 1), ("Unresolved", 0, 1)]
    assert [(r["total"], r["matched"], r["unmatched"]) for r in data["careers"]] == [
        (2, 1, 1), (1, 1, 0), (0, 0, 0), (1, 0, 1)]
    assert data["all"][0]["last_seen"] == "2026-12-15T11:00:00+00:00"
    assert data["all"][3]["last_seen"] is None


def test_missing_or_incomplete_baseline_preserves_only_totals(snapshot):
    assert len(coverage_web._company_matches()["all"]) == 1
    snapshot.write_text("company,coverage\nOne,Connected\n", encoding="utf8")
    rows = coverage_web._company_matches()["careers"]
    assert len(rows) == 1 and rows[0]["matched"] == 1


def test_busy_catalog_is_unknown(monkeypatch):
    def busy():
        raise sqlite3.OperationalError("busy")
    monkeypatch.setattr(employer_jobs, "snapshot", busy)
    assert coverage_web._company_matches() is None


def test_public_page_setup_explains_both_switches(tmp_path, monkeypatch):
    monkeypatch.setattr(source_watch, "root", lambda: tmp_path)
    monkeypatch.setattr(source_watch, "status", lambda: {})
    board = dict(source="boards", enabled=True, interval_minutes=60)
    monkeypatch.setattr(collection, "status", lambda: {"schedules": [board]})
    assert coverage_web.search_status_data() == {"enabled": False, "interval_minutes": None}
    (tmp_path / "enabled").touch()
    assert coverage_web.search_status_data()["interval_minutes"] == 60
    board["enabled"] = False
    assert coverage_web.search_status_data() == {"enabled": True, "interval_minutes": None}
    html = coverage_ui.page()
    assert "python -m jobfinder.source_watch --enable" in html
    assert "Employer boards" in html and 'href="/collection">Schedules' in html
    assert 'id="match-scope"' in html and "Careers pages only" in html
