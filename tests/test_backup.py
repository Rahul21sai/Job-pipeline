"""Backup and restore must never change or replace the live workspace."""
from contextlib import closing
import json
import os
import sqlite3
import time

import pytest

from jobfinder import backup, config, monitor_state, store, watch


PRIVATE = ("jobfinder.yml", "master/resume.tex", "output/Example/resume.pdf", "jds/example.txt",
           "data/referrals/contacts.csv", "data/market-evidence.local.json",
           "data/targets/extra.local.json", "data/daily_state.json")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "data").mkdir(parents=True)
    (root / "private").mkdir()
    (root / "private" / "monitor.json").write_text('{"delivery": "telegram", "prepare": true}')
    (root / "private" / "priority-master.txt").write_text("Example Engineer")
    (root / ".env").write_text("TELEGRAM_BOT_TOKEN=private-value")
    for name in PRIVATE:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(name)
    for name in (".gitkeep", "data/companies.json"):  # Shipped with every checkout.
        (root / "output" / ".gitkeep").touch()
        (root / name).touch()
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setattr(config, "DB_PATH", root / "data" / "jobfinder.db")
    monkeypatch.setattr(watch, "STATE", root / "data" / "priority-watch.db")
    with store.session() as db:
        db.execute("INSERT INTO applications(company,role,created_at,updated_at) "
                   "VALUES('Example','Engineer','2026-12-13','2026-12-13')")
    with closing(monitor_state.connect()) as db, db:
        watch._init(db)
        for ident, state in (("id:1", "sent"), ("id:2", "uncertain")):
            db.execute("INSERT INTO priority_posts VALUES('b',?,'t','l','u',1,1,NULL,1,?)", (ident, state))
    return root


def states(path):
    with closing(sqlite3.connect(path)) as db:
        return dict(db.execute("SELECT ident,state FROM priority_posts"))


def test_round_trip_keeps_receipts_and_disables_alerts(workspace, tmp_path, capsys):
    assert backup.main(["create", "--to", str(tmp_path / "safe")]) == 0
    [copy] = (tmp_path / "safe").iterdir()
    assert "Not included: .env" in capsys.readouterr().out
    assert not any("private-value" in p.read_text(errors="ignore") for p in copy.rglob("*") if p.is_file())
    if os.name != "nt":
        assert all(p.stat().st_mode & 0o077 == 0 for p in (copy, *copy.rglob("*")))
    assert backup.main(["verify", str(copy)]) == 0
    target = tmp_path / "fresh"
    (target / "output").mkdir(parents=True)
    (target / "output" / ".gitkeep").touch()  # A fresh clone already has this.
    assert backup.main(["restore", str(copy), "--into", str(target)]) == 0
    assert {name: (target / name).read_text() for name in PRIVATE} == {name: name for name in PRIVATE}
    assert not (copy / "data/companies.json").exists()
    assert states(target / "data/priority-watch.db") == {"id:1": "sent", "id:2": "uncertain"}
    with closing(sqlite3.connect(target / "data/jobfinder.db")) as db:
        assert db.execute("SELECT company FROM applications").fetchall() == [("Example",)]
    assert json.loads((target / "private/monitor.json").read_text()) == {
        "delivery": "preview", "prepare": True}
    assert json.loads((workspace / "private/monitor.json").read_text())["delivery"] == "telegram"


def test_restore_refuses_to_replace_existing_data(workspace, tmp_path):
    copy = backup.create(tmp_path / "safe")
    before = (workspace / "data/jobfinder.db").read_bytes()
    assert backup.main(["restore", str(copy), "--into", str(workspace)]) == 1
    assert (workspace / "data/jobfinder.db").read_bytes() == before


@pytest.mark.parametrize("damage", ["change", "delete", "add", "manifest"])
def test_damaged_backup_is_never_restored(workspace, tmp_path, damage):
    copy = backup.create(tmp_path / "safe")
    master = copy / "private" / "priority-master.txt"
    if damage == "change":
        master.write_text("Someone else")
    elif damage == "delete":
        master.unlink()
    elif damage == "add":
        (copy / "extra.txt").write_text("x")
    else:
        (copy / "manifest.json").unlink()
    assert backup.main(["restore", str(copy), "--into", str(tmp_path / "fresh")]) == 1
    assert not (tmp_path / "fresh").exists()


def test_running_monitor_or_inside_folder_blocks_backup(workspace, tmp_path):
    with monitor_state.singleton():
        assert backup.main(["create", "--to", str(tmp_path / "safe")]) == 1
    assert backup.main(["create", "--to", str(workspace / "private/copies")]) == 1
    assert not list((tmp_path / "safe").iterdir())
    assert not (workspace / "private/copies").exists()


def test_failed_copy_leaves_no_partial_backup(workspace, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "_inspect", lambda _: (_ for _ in ()).throw(ValueError("disk")))
    assert backup.main(["create", "--to", str(tmp_path / "safe")]) == 1
    assert list((tmp_path / "safe").iterdir()) == []


def test_restored_workspace_does_not_resend(workspace, tmp_path, monkeypatch):
    target = tmp_path / "fresh"
    backup.restore(backup.create(tmp_path / "safe"), target)
    monkeypatch.setattr(watch, "STATE", target / "data/priority-watch.db")
    from jobfinder import monitor
    source = monitor.Source("b", "Example", 60)
    now = int(time.time())
    with closing(monitor_state.connect()) as db:
        monitor_state.start(db, monitor.Settings((source,), "telegram", False), now)
        assert monitor_state.reserve(db, now) is None
