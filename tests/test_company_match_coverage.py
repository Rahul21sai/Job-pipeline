"""Source health counts from synthetic receipts, without opening a jobs database."""
import sqlite3
from types import SimpleNamespace

import pytest

from jobfinder import collection, config, coverage_outcomes, coverage_ui, coverage_web, employer_jobs, source_watch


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


def test_source_health_includes_only_public_summary_fields(tmp_path, monkeypatch):
    data = dict(companies=100, matched=65, previous_matched=62, recovered=5, regressed=2,
                checked_at="2026-12-20T13:22:00+00:00", sweep_id="private-run",
                gap_reasons={"Pending": 4, "Access limited": 9, "Manual research": 15,
                             "Review source": 7, "Invalid": -1, "https://secret.invalid/": 30})
    monkeypatch.setattr(coverage_outcomes, "latest", lambda: data)
    monkeypatch.setattr(coverage_web.coverage, "status", lambda: {"targets": [], "running": False})
    monkeypatch.setattr(coverage_web.coverage, "_path", lambda: tmp_path / "coverage.json")
    monkeypatch.setattr(coverage_web, "search_status_data", lambda: {})
    monkeypatch.setattr(coverage_web, "_company_matches", lambda: None)
    schedule = dict(source="boards", enabled=True, interval_minutes=60, next_run_at=None)
    monkeypatch.setattr(collection, "status", lambda: {"schedules": [schedule]})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    result = coverage_web.status(request)
    assert result["company_matches"] is None  # Latest completed sweep survives a busy live catalog.
    assert result["outcomes"] == {
        "companies": 100, "matched": 65, "recovered": 5, "regressed": 2,
        "compared": True, "checked_at": data["checked_at"],
        "top_gaps": [{"reason": "Manual research", "count": 15},
                     {"reason": "Access limited", "count": 9}, {"reason": "Review source", "count": 7}],
    }
    data.update(previous_matched=None, recovered=0, regressed=0, gap_reasons={})
    assert not coverage_web._outcomes()["compared"] and not coverage_web._outcomes()["top_gaps"]
    data.clear()
    assert coverage_web.status(request)["outcomes"] is None


@pytest.mark.parametrize("bad", [{"matched": 11}, {"regressed": -1}, {"companies": False},
                                 {"checked_at": "invalid"}, {"recovered": "1"}])
def test_invalid_report_hides_summary(monkeypatch, bad):
    receipt = dict(companies=10, matched=4, recovered=1, regressed=0, checked_at="2026-12-20T13:00:00Z")
    monkeypatch.setattr(coverage_outcomes, "latest", lambda: {**receipt, **bad})
    assert coverage_web._outcomes() is None


def test_summary_starts_hidden_and_links_to_openings():
    html = coverage_ui.page()
    assert 'id="coverage-outcomes" aria-labelledby="outcome-label" hidden' in html
    assert 'href="/openings?scope=companies&amp;india=true"' in html
    assert 'href="/openings?scope=companies">Fresh openings</a>' in html
    assert "renderOutcomes(data.outcomes" in html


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
