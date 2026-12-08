"""No HTTP, bot, credentials, wall-clock waits or existing job database needed."""

import sqlite3

import pytest

from jobfinder import watch

T = 1_750_000_000


@pytest.fixture
def run(tmp_path):
    path = tmp_path / "watch.db"
    sent = []

    def scan(at, rows, board="ashby:demo", send=True, undated=False, deliver=None):
        with sqlite3.connect(path) as db:
            db.row_factory = sqlite3.Row
            watch._init(db)

            def fake(_):
                if isinstance(rows, Exception):
                    raise rows
                return rows

            return watch._scan(
                db,
                board,
                "Example",
                at,
                900,
                fake,
                send,
                undated,
                deliver or (lambda msg, cfg: sent.append(msg) or True),
                {},
            )

    return scan, sent


def job(number, pub=None, end=None, title="Software Engineer II"):
    return title, "Remote - United States", f"https://example.org/jobs/{number}", pub, end


def test_first_scan_silent_two_equal_titles_are_distinct_and_repeats_silent(run):
    scan, sent = run
    scan(T, {"id:1": job(1, T - 900)})
    assert sent == []
    newer = {"id:1": job(1, T - 900), "id:2": job(2, T + 10), "id:3": job(3, T + 20)}
    scan(T + 900, newer)
    scan(T + 1800, newer)
    assert len(sent) == 2
    assert "Remote · US" in sent[0]
    assert "First observed:" in sent[0] and "Employer publication:" in sent[0]


def test_dry_run_and_undated_delivery_are_opt_in(run):
    scan, sent = run
    scan(T, {}, send=False)
    newer = {"url:/1": job(1)}
    lines = scan(T + 900, newer, send=False)
    assert "unknown; first appearance only" in "\n".join(lines)
    scan(T + 1800, newer)
    assert not sent
    scan(T + 2700, newer, undated=True)
    assert len(sent) == 1


def test_backfill_expired_non_target_and_disappeared_are_never_sent(run):
    scan, sent = run
    scan(T, {})
    observed = {
        "o": job(1, T - 100),
        "x": job(2, T + 1, T + 10),
        "q": job(3, T + 1, title="Senior Software Engineer"),
        "s": job(4, T + 1, title="QA Engineer"),
        "d": job(5, T + 1),
    }
    scan(T + 900, observed, send=False)
    scan(T + 1800, {})
    scan(T + 2700, observed, undated=True)
    assert not sent


def test_gap_rebaselines_and_rate_limit_blocks_sibling_boards(run):
    scan, sent = run
    scan(T, {})
    with pytest.raises(watch.WatchError, match="Cooldown saved"):
        scan(T + 900, watch.Limited("7200"))
    assert "next check" in scan(T + 1000, AssertionError(), board="ashby:another")[0]
    scan(T + 900 + 7200, {"live": job(1, T + 8000)})
    assert len(sent) == 1
    scan(T + 3 * watch.DAY, {"new": job(2, T + 3 * watch.DAY)})
    assert len(sent) == 1


def test_too_soon_does_not_fetch_and_bad_snapshot_does_not_initialize(run):
    scan, sent = run
    with pytest.raises(watch.WatchError):
        scan(T, ValueError())
    assert "next check" in scan(T + 100, ValueError())[0]
    scan(T + 900, {"id:1": job(1, T + 850)})
    assert not sent


def test_delivery_ambiguous_is_not_retried(run):
    scan, sent = run
    scan(T, {})
    rows = {"id:1": job(1, T + 10)}
    with pytest.raises(watch.WatchError, match="uncertain"):
        scan(T + 900, rows, deliver=lambda *_: False)
    scan(T + 1800, rows)
    assert not sent


def test_greenhouse_update_is_not_publication():
    data = {
        "jobs": [
            {
                "id": 9,
                "title": "SDE I",
                "location": {"name": "India"},
                "absolute_url": "https://example.org/j/9",
                "updated_at": watch._stamp(T),
            }
        ],
        "meta": {"total": 1},
    }
    rows = watch.snapshot("greenhouse:demo", lambda url: data)
    assert rows["id:9"][3] is None
    data["meta"]["total"] = 2
    with pytest.raises(watch.WatchError, match="partial"):
        watch.snapshot("greenhouse:demo", lambda url: data)


def test_ashby_ignores_unlisted_and_falls_back_to_identity_url():
    data = {
        "jobs": [
            {
                "title": "AI Engineer",
                "location": "Bengaluru",
                "jobUrl": "https://example.org/j/r1#foo",
                "publishedAt": watch._stamp(T),
                "isRemote": True,
            },
            {"title": "secret", "isListed": False},
        ]
    }
    rows = watch.snapshot("ashby:demo", lambda _: data)
    assert list(rows) == ["url:https://example.org/j/r1"]
    assert rows[next(iter(rows))][3] == T
    assert "Remote" in rows[next(iter(rows))][1]


def test_lever_paginates_and_does_not_label_created_as_published():
    urls = []
    batch = [
        {"id": str(i), "text": "SDE I", "hostedUrl": f"https://example.org/{i}", "createdAt": T}
        for i in range(100)
    ]

    def fetch(url):
        urls.append(url)
        return [] if "skip=100" in url else batch

    result = watch.snapshot("lever:demo", fetch, lambda _: None)
    assert len(result) == 100 and len(urls) == 2
    assert result["id:1"][3] is None


def test_verified_board_selector_and_fixed_rate_floor():
    with pytest.raises(SystemExit):
        watch.main(["--board", "greenhouse:https://foo.invalid"])
    with pytest.raises(SystemExit):
        watch.main(["--board", "greenhouse:okta", "--interval-minutes", "1"])


def test_only_uncertain_deliveries_can_be_resolved(run, tmp_path):
    scan, sent = run
    scan(T, {})
    rows = {"id:1": job(1, T + 10)}
    with pytest.raises(watch.WatchError):
        scan(T + 900, rows, deliver=lambda *_: False)
    with sqlite3.connect(tmp_path / "watch.db") as db:
        with pytest.raises(watch.WatchError):
            watch._resolve(db, "ashby:elsewhere", "id:1", False)
        watch._resolve(db, "ashby:demo", "id:1", False)
    scan(T + 1800, rows)
    assert len(sent) == 1
