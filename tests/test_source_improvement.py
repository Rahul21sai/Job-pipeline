import asyncio
import sqlite3
from threading import Event

import pytest

from jobfinder import source_improvement as loop
from jobfinder.discover.base import JobPosting


@pytest.fixture
def folder(tmp_path, monkeypatch):
    data = tmp_path / "data"
    base = tmp_path / "private" / "company-review"
    base.mkdir(parents=True)
    (data / "targets").mkdir(parents=True)
    (data / "targets/extra_boards.json").write_text("[]")
    monkeypatch.setattr(loop.config, "ROOT", tmp_path)
    monkeypatch.setattr(loop.config, "DATA_DIR", data)
    monkeypatch.setattr(loop.config, "DB_PATH", data / "jobfinder.db")
    monkeypatch.setattr(loop.config, "hosted", lambda: False)
    with sqlite3.connect(loop.config.DB_PATH) as db:
        db.executescript("""
          CREATE TABLE collection_schedules(source TEXT,enabled INT);
          INSERT INTO collection_schedules VALUES('boards',1);
          CREATE TABLE workbench_runs(id INT,finished TEXT,successful INT);
          INSERT INTO workbench_runs VALUES (1,'done',3),(2,NULL,0);
        """)
    for file in ("enabled", "improve-enabled", "live.jsonl"):
        (base / file).touch()
    return base


def candidate(**kwargs):
    origin = "https://example.org/"
    values = dict(seed=origin, source_url=origin, url="https://jobs.lever.co/acme",
                  company="Acme", board_id="lever:acme", kind="board",
                  checked_at=loop.watch._stamp(), id="candidate")
    values.update(kwargs)
    return values


def posting(**kwargs):
    fields = dict(source="lever:acme", company="Acme", board_posting_id="role-1",
                  title="Software Engineer", url="https://jobs.lever.co/acme/role-1")
    fields.update(kwargs)
    return JobPosting(**fields)


def test_verified_board_joins_registry_once_and_respects_revocation(folder, monkeypatch):
    monkeypatch.setattr(loop.extra_registry.Board, "fetch", lambda self: [posting()])
    known = set()
    assert loop._board(candidate(), known)[0] == "connected"
    assert loop._board(candidate(), known)[0] == "held"
    assert [b.key for b in loop.extra_registry.load()] == ["lever:acme"]
    loop.watch._write(folder / "decisions.json", {"lever:Acme": "hold"})
    assert not loop.extra_registry.load()


@pytest.mark.parametrize("found,state", [
    ([], "empty"), ([posting(source_expires_at=1)], "empty"),
    ([posting(board_posting_id="unknown")], "review"),
    ([posting(), posting(url="https://jobs.lever.co/other/role-1")], "review"),
    ([posting(url="https://jobs.lever.co/acme")], "review"),
    ([posting(company="Acme India")], "review")
])
def test_no_unverified_board(folder, monkeypatch, found, state):
    monkeypatch.setattr(loop.extra_registry.Board, "fetch", lambda self: found)
    assert loop._board(candidate(), set())[0] == state
    assert not (folder / "improved-boards.json").exists()


def test_identity_guards_precede_network(folder, monkeypatch):
    def fail(*a):
        pytest.fail("unexpected network call")
    monkeypatch.setattr(loop.extra_registry.Board, "fetch", fail)
    assert loop._board(candidate(company="Acme Group"), set())[0] == "review"
    assert loop._board(candidate(board_id="lever:another"), set())[0] == "held"
    monkeypatch.setattr(loop.extra_registry.board_registry, "board_info", lambda *_: ("Acme", "blocked"))
    assert loop._board(candidate(), set())[0] == "review"


def test_page_needs_same_employer_and_job_link(folder, monkeypatch):
    row = candidate(kind="page", url="https://example.org/careers", board_id="")
    owners = {row["seed"]: [("Acme", "employer", "")]}
    class Reader:
        async def _one(self, url):
            assert url == row["url"]
            return {"state": "Read"}

    def check(body, record=row):
        return asyncio.run(loop._check(record, owners, set(), Reader(), {row["url"]: body}))[0]
    assert check("", dict(row, url="https://example.net/careers")) == "held"
    assert check('<a href="/about">Our team</a>') == "empty"
    assert not (folder / "improved-sites.json").exists()
    owners["https://example.org/products/tool"] = [("Example Tool", "organization_link", "")]
    assert check('<a href="/jobs/12345">Backend Engineer</a>') == "review"
    assert not (folder / "improved-sites.json").exists()
    del owners["https://example.org/products/tool"]
    assert check('<a href="/jobs/12345">Backend Engineer</a>') == "connected"
    assert list(loop.watch.additional_sites()) == [("Acme", row["url"], "careers_link")]
    owners[row["seed"]].append(("Other", "employer", ""))
    assert check("") == "held"


def test_hourly_guard_and_settled_sweeps(folder, monkeypatch):
    calls = []
    def measure(*, sweep_id, **kwargs):
        calls.append(sweep_id)
        return {"matched": 3, "unmatched": 4}
    async def batch(stop):
        calls.append("batch")
        return {"empty": 2}
    monkeypatch.setattr(loop, "_batch", batch)
    monkeypatch.setattr(loop.candidates, "refresh", lambda: {"current": 3})
    monkeypatch.setattr(loop.coverage_outcomes, "record", measure)
    assert loop.tick()["results"] == {"empty": 2}
    assert loop.tick()["candidates"] == 3
    assert calls == ["scan:1", "batch"]
    with sqlite3.connect(loop.config.DB_PATH) as db:
        db.execute("UPDATE workbench_runs SET finished='done',successful=1 WHERE id=2")
    assert loop.tick()["measured"] == 2
    assert calls == ["scan:1", "batch", "scan:2"]
    with sqlite3.connect(loop.config.DB_PATH) as db:
        db.execute("UPDATE collection_schedules SET enabled=0")
    assert not loop.tick()
    assert len(calls) == 3


def test_requires_local_owner_opt_in_and_single_worker(folder, monkeypatch):
    with sqlite3.connect(folder / "improvement.lock") as db:
        db.execute("BEGIN IMMEDIATE")
        assert not loop.tick()
    (folder / "improve-enabled").unlink()
    assert not loop.tick()
    (folder / "improve-enabled").touch()
    monkeypatch.setattr(loop.config, "hosted", lambda: True)
    assert not loop.tick()
    assert not (folder / "improvement-status.json").exists()


def test_outcome_feedback_prefers_unmatched_and_regressed_records(folder):
    report = folder.parent / "coverage-outcomes"
    report.mkdir()
    (report / "latest.csv").write_text(
        "Company,Jobs seen in 24h,Outcome\nLost,0,Regressed\nGap,0,Unchanged\nCurrent,1,Unchanged\n")
    rows = [dict(company=n, individual_links=1, board_id="") for n in ("Gap", "Current", "Lost")]
    assert [r["company"] for r in sorted(rows, key=loop._priority())] == ["Lost", "Gap", "Current"]


def test_batch_isolates_transient_failures(folder, monkeypatch):
    monkeypatch.setattr(loop.watch, "inventory", lambda: {})
    monkeypatch.setattr(loop.candidates, "due", lambda **kw: [candidate(id="a"), candidate(id="b")])
    seen = {}
    monkeypatch.setattr(loop.candidates, "record", lambda key, state, **kw: seen.update({key: state}))
    async def check(row, *_):
        if row["id"] == "a":
            raise TimeoutError("internal network detail")
        return "empty", "No jobs"
    monkeypatch.setattr(loop, "_check", check)
    assert asyncio.run(loop._batch(Event())) == {"retry": 1, "empty": 1}
    assert seen == {"a": "retry", "b": "empty"}
    assert not (folder / "improved-boards.json").exists()
