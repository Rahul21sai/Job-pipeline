import json
from jobfinder.discover import board_registry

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
