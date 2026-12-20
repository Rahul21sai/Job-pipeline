import csv
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from jobfinder import config, coverage_outcomes as outcomes


@pytest.fixture
def local(monkeypatch, tmp_path):
    db = tmp_path / "data/jobfinder.db"
    db.parent.mkdir()
    db.touch()
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(config, "hosted", lambda: False)
    private = tmp_path / "private"
    private.mkdir()
    register = {"One & Co": {"targets": ["greenhouse:one"]},
                "Two": {"targets": ["workday:two"]}, "Three": {"targets": []}}
    boards = [{"id": "greenhouse:one", "state": "jobs", "jobs": 80, "detail": "do-not-export"},
              {"id": "workday:two", "state": "failed", "jobs": 0}]
    monkeypatch.setattr(outcomes.coverage, "status", lambda: {"targets": boards})
    cards = []
    # Ignore even plausible precomputed totals. Count only the actual dashboard cards.
    monkeypatch.setattr(outcomes.employer_jobs, "snapshot",
                        lambda *, timeout: (register, cards, {"One & Co": 80, "Two": 3}))
    return private / "coverage-outcomes", cards


def card(index, *owners, url=None, title="Engineer"):
    return ({"url": url or f"https://example.org/jobs/{index}", "title": title, "company": "Official",
             "last_seen": "2026-12-20T10:10:00+00:00"}, set(owners))


def read_csv(folder):
    with (folder / "latest.csv").open(encoding="utf-8-sig", newline="") as stream:
        return {r["Company"]: r for r in csv.DictReader(stream)}


def test_full_snapshot_prevents_double_counting_and_distinguishes_board_counts(local):
    folder, cards = local
    cards.extend([card(1, "One & Co", "Two"), card(2, "One & Co"), card(3, "Unknown")])
    (folder.parent / "page-verification.csv").write_text(
        "company,state,detail\nThree,Unconfirmed,do-not-export\n", encoding="utf8")
    summary = outcomes.record(sweep_id="board:1")
    assert summary == outcomes.latest()
    assert summary["companies"] == 3 and summary["matched"] == 2 and summary["unmatched"] == 1
    assert summary["jobs"] == 3 and summary["matched_jobs"] == 2
    assert summary["previous_matched"] is None
    assert summary["regressed"] == summary["recovered"] == 0
    rows = read_csv(folder)
    assert rows["One & Co"]["Jobs seen in 24h"] == "2"
    assert rows["One & Co"]["Posting"] == "https://example.org/jobs/1"
    assert parse_qs(urlsplit(rows["One & Co"]["Open in RoleTrail"]).query) == {"employer": ["One & Co"]}
    assert "failed" in rows["Two"]["Board state"] and not rows["Two"]["Gap reason"]
    assert rows["Three"]["Gap reason"] == "Unconfirmed"
    assert rows["Three"]["Posting"] == ""
    assert "do-not-export" not in (folder / "latest.csv").read_text(encoding="utf8")
    cards[:] = [card(4, "Three"), card(5, "Two"), card(6, "Two")]
    updated = outcomes.record(sweep_id="page:2")
    assert updated["previous_matched"] == 2
    assert updated["regressed"] == updated["recovered"] == updated["increased"] == 1
    rows = read_csv(folder)
    assert rows["One & Co"]["Previous jobs"] == "2" and rows["One & Co"]["Change"] == "-2"
    assert rows["One & Co"]["Gap reason"] == "Source returned jobs but none are visible"
    assert rows["Three"]["Outcome"] == "Recovered"
    assert rows["Two"]["Outcome"] == "Increased"


def test_seed_only_from_matching_register_and_compare_real_zero(local):
    folder, cards = local
    (folder.parent / "employer-openings.csv").write_text(
        "Company,Jobs seen in 24h\nOne & Co,8\nTwo,0\nThree,1\n", encoding="utf8")
    cards.extend([card(1, "One & Co"), card(2, "Two")])
    first = outcomes.record(sweep_id=100)
    assert first["previous_matched"] == 2
    assert first["decreased"] == first["recovered"] == first["regressed"] == 1
    cards.clear()
    empty = outcomes.record(sweep_id=101)
    assert empty["matched"] == 0 and empty["regressed"] == 2
    assert read_csv(folder)["Two"]["Gap reason"] == "Board check failed"


def test_idempotent_across_replays_after_rollover(local, monkeypatch):
    folder, cards = local
    (folder.parent / "employer-openings.csv").write_text(
        "Company,Jobs seen in 24h\nOne & Co,8\n", encoding="utf8")
    monkeypatch.setattr(outcomes, "_HISTORY", 2)
    assert outcomes.record(sweep_id="board:1")["previous_matched"] is None
    outcomes.record(sweep_id="board:2")
    cards.append(card(1, "Two"))
    latest = outcomes.record(sweep_id="page:2")
    cards.clear()
    for key in ("page:2", "board:2", "board:1"):
        assert outcomes.record(sweep_id=key) == latest
    assert read_csv(folder)["Two"]["Jobs seen in 24h"] == "1"
    trend = json.loads((folder / "trend.json").read_text(encoding="utf8"))
    assert [r["sweep_id"] for r in trend] == ["board:2", "page:2"]


def test_timeout_keeps_previous_files_and_id_is_retryable(local, monkeypatch):
    folder, cards = local
    cards.append(card(1, "One & Co"))
    previous = outcomes.record(sweep_id="board:1")
    old = (folder / "latest.csv").read_bytes()
    with monkeypatch.context() as patch:
        def slow(*, timeout):
            assert timeout == 0.25
            raise TimeoutError("do-not-export")
        patch.setattr(outcomes.employer_jobs, "snapshot", slow)
        assert outcomes.record(sweep_id="board:2", timeout=0.25) == {}
    assert outcomes.latest() == previous and (folder / "latest.csv").read_bytes() == old
    cards.clear()
    assert outcomes.record(sweep_id="board:2")["regressed"] == 1


def test_private_query_strings_are_never_published_and_cells_are_safe(local):
    folder, cards = local
    cards.extend([card(1, "Two", url="https://example.org/jobs/1?token=do-not-export"),
                  card(2, "Two", title="=1+2"),
                  card(3, "Three", url="https://job-boards.greenhouse.io/embed/job_app?for=squarespace&token=8402025")])
    outcomes.record(sweep_id="page:3")
    rows = read_csv(folder)
    assert rows["Two"]["Posting"] == "https://example.org/jobs/2"
    assert rows["Two"]["Example role"] == "'=1+2"
    assert rows["Three"]["Posting"].endswith("token=8402025")
    assert "do-not-export" not in (folder / "latest.csv").read_text(encoding="utf8")


def test_stale_board_and_page_evidence_cannot_be_reported_as_a_current_check(local):
    folder, _ = local
    outcomes.coverage.status()["targets"][0]["checked_at"] = "2001-01-01T00:00:00+00:00"
    (folder.parent / "page-verification.csv").write_text(
        "company,state,checked_at\nThree,Verified,2001-01-01T00:00:00+00:00\n", encoding="utf8")
    assert outcomes.record(sweep_id=None) == {}
    assert outcomes.record(sweep_id="page:4")["gap_reasons"]["Source check needs refreshing"] == 2
    rows = read_csv(folder)
    assert rows["Three"]["Page verification"] == "Stale"
    assert "Stale" in rows["One & Co"]["Board state"]


def test_hosted_and_other_workspaces_do_not_read_or_write(local, monkeypatch):
    folder, _ = local
    monkeypatch.setattr(outcomes.employer_jobs, "snapshot", lambda **_: pytest.fail("unexpected snapshot"))
    monkeypatch.setattr(config, "hosted", lambda: True)
    assert outcomes.record(sweep_id="page:1") == outcomes.latest() == {}
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(config, "DB_PATH", folder.parent / "replay.db")
    assert outcomes.record(sweep_id="page:1") == outcomes.latest() == {}
    assert not folder.exists()
