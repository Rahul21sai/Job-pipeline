import json
import pytest

from jobfinder.discover import ats_boards, board_registry

MAP = {"verified": [
    {"ats": "greenhouse", "slug": "okta", "india": 98, "total": 333},
    {"ats": "greenhouse", "slug": "stripe", "india": 42, "total": 702},
    {"ats": "ashby", "slug": "snowflake", "india": 14, "total": 349},
    {"ats": "lever", "slug": "meesho", "india": 100, "total": 878},
    {"ats": "greenhouse", "slug": "nowhere", "india": 0, "total": 5}],
    "rejected": [{"ats": "greenhouse", "slug": "linkedin", "india": 2,
                  "rejected_because": "LI Test Company sandbox board"}],
    "unresolved": ["Goldman Sachs"]}


def test_load_groups_by_platform(tmp_path):
    p = tmp_path / "m.json"
    p.write_text(json.dumps(MAP), encoding="utf-8")
    got = board_registry.load(p)
    assert got["greenhouse"] == ["okta", "stripe", "nowhere"]
    assert got["ashby"] == ["snowflake"]
    assert got["lever"] == ["meesho"]


def test_rejected_boards_are_never_loaded(tmp_path):
    # Greenhouse slug 'linkedin' resolves to 'LI Test Company', a sandbox board
    # with 53 junk postings. Admitting it would feed noise daily.
    p = tmp_path / "m.json"
    p.write_text(json.dumps(MAP), encoding="utf-8")
    assert "linkedin" not in board_registry.load(p)["greenhouse"]


def test_india_boards_filters_zero_india(tmp_path):
    p = tmp_path / "m.json"
    p.write_text(json.dumps(MAP), encoding="utf-8")
    assert "nowhere" not in board_registry.india_boards(p)["greenhouse"]


def test_missing_file_returns_empty_not_an_exception(tmp_path):
    assert board_registry.load(tmp_path / "absent.json") == {
        "greenhouse": [], "lever": [], "ashby": []}


@pytest.mark.parametrize("kind", board_registry.PLATFORMS)
def test_unsupported_boards_are_auditable_but_never_fetched(tmp_path, monkeypatch, kind):
    path = tmp_path / "registry.json"
    entry = {"ats": kind, "slug": "old", "company": "Old Co", "india": 5,
             "reason": "An unrelated employer owns this board."}
    path.write_text(json.dumps({"unsupported": [entry]}), encoding="utf-8")
    monkeypatch.setattr(board_registry, "DEFAULT_PATH", path)
    assert board_registry.load()[kind] == ["old"]
    assert board_registry.india_boards()[kind] == []
    assert board_registry.board_info(kind, "old") == ("Old Co", entry["reason"])
    with pytest.raises(ats_boards.UnsupportedBoard, match="unrelated employer"):
        ats_boards.adapter(kind)("old", "Overridden", get_json=lambda _: pytest.fail("called"))


def test_board_identity_is_scoped_to_provider_and_tracks_registry_updates(tmp_path, monkeypatch):
    path = tmp_path / "registry.json"
    entry = {"ats": "ashby", "slug": "org-co", "company": "Org Co"}
    path.write_text(json.dumps({"verified": [entry],
                                "unsupported": [dict(entry, ats="greenhouse")]}), encoding="utf-8")
    monkeypatch.setattr(board_registry, "DEFAULT_PATH", path)
    assert board_registry.board_info("greenhouse", "org-co")[1]
    [listing] = ats_boards.ashby("org-co", get_json=lambda _: {"jobs": [{"id": 123}]})
    assert listing.company == "Org Co"
    path.write_text("{}", encoding="utf-8")
    assert board_registry.board_info("ashby", "org-co") == ("org-co", "")
