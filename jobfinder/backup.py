"""Back up the local workspace and restore it into a separate, empty folder."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from . import config, monitor_state, watch

DEFAULT = Path.home() / "RoleTrail-backups"
# Every private path that .gitignore keeps out of Git, apart from secrets and caches.
PRIVATE = ("private/**/*", "master/**/*", "output/**/*", "jds/**/*", "data/referrals/**/*",
           "data/*.local.json", "data/targets/*.local.json", "data/daily_state.json",
           "jobfinder.yml")
MANIFEST = "manifest.json"
SETTINGS = "private/monitor.json"
STAGING = ".roletrail-restore-"
NOT_INCLUDED = ("Not included: .env, saved account logins and the key for encrypted application "
                "answers. Keep those separately, with any files stored outside this checkout.")


def _databases():
    return {"jobfinder.db": Path(config.DB_PATH), "priority-watch.db": Path(watch.STATE)}


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _inspect(path):
    """Row counts for every table, after SQLite's own integrity check."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError(f"{path.name} failed the SQLite integrity check.")
        tables = [row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        rows = {name: db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in tables}
        return {"rows": rows, "broken_links": len(db.execute("PRAGMA foreign_key_check").fetchall())}


def _copy_database(source, target):
    with closing(sqlite3.connect(source, timeout=10)) as live, closing(sqlite3.connect(target)) as copy:
        live.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")


def _files(root):
    return sorted(path for path in root.rglob("*") if path.is_file() and path != root / MANIFEST)


def _private_files(root):
    """Skip placeholders, links and login files, which must be kept separately."""
    found = {path for pattern in PRIVATE for path in root.glob(pattern)}
    return sorted(path for path in found if path.is_file() and not path.is_symlink()
                  and path.name not in (".gitkeep", ".DS_Store", ".env")
                  and not path.name.startswith(".env."))


def create(destination: Path) -> Path:
    if config.hosted():
        raise ValueError("Backups cover the local workspace only.")
    databases = {name: path for name, path in _databases().items() if path.is_file()}
    if not databases:
        raise ValueError("No local databases found. Nothing to back up.")
    destination = destination.expanduser().resolve()
    if destination.is_relative_to(config.ROOT.resolve()):
        raise ValueError("Choose a backup folder outside this checkout.")
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    created = datetime.now(timezone.utc)
    final = destination / created.strftime("roletrail-%Y%m%dT%H%M%S%fZ")
    # The monitor lock keeps both databases at the same point in time.
    with monitor_state.singleton():
        work = Path(tempfile.mkdtemp(prefix=".partial-", dir=destination))
        try:
            (work / "data").mkdir()
            for name, path in databases.items():
                _copy_database(path, work / "data" / name)
            for path in _private_files(config.ROOT):
                copy = work / path.relative_to(config.ROOT)
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, copy)
            manifest = {
                "created": created.isoformat(timespec="seconds"),
                "root": str(config.ROOT.resolve()),
                "databases": {name: _inspect(work / "data" / name) for name in databases},
                "files": {path.relative_to(work).as_posix(): _digest(path) for path in _files(work)},
            }
            (work / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            for path in (work, *work.rglob("*")):
                path.chmod(0o700 if path.is_dir() else 0o600)
            os.replace(work, final)
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            raise
    return final


def verify(backup: Path) -> dict:
    try:
        manifest = json.loads((backup / MANIFEST).read_text(encoding="utf-8"))
        expected, databases = manifest["files"], manifest["databases"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("This folder is not a complete RoleTrail backup.") from None
    if {path.relative_to(backup).as_posix(): _digest(path) for path in _files(backup)} != expected:
        raise ValueError("Backup files are missing, added or changed. Do not restore this copy.")
    for name, recorded in databases.items():
        if _inspect(backup / "data" / name) != recorded:
            raise ValueError(f"{name} does not match its recorded contents.")
    return manifest


def _occupied(target):
    """Any private file or database, including SQLite side files, in the target."""
    found = [path.relative_to(target).as_posix() for path in _private_files(target)]
    return found + [path.relative_to(target).as_posix() for path in target.glob("data/*.db*")]


def _move_saved_paths(database, old_root, new_root):
    """Prepared files are stored with absolute paths. Point them at the new folder."""
    with closing(sqlite3.connect(database)) as db, db:
        for column in ("pdf_path", "tex_path"):
            for ident, value in db.execute(
                    f"SELECT id,{column} FROM applications WHERE {column}!=''").fetchall():
                path = Path(value)
                if path.is_relative_to(old_root):
                    db.execute(f"UPDATE applications SET {column}=? WHERE id=?",
                               (str(new_root / path.relative_to(old_root)), ident))


def _stage(backup, staging, target, manifest):
    """Build and check the complete result before the target changes."""
    for name in manifest["files"]:
        (staging / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backup / name, staging / name)
    for name, recorded in manifest["databases"].items():
        if _inspect(staging / "data" / name) != recorded:
            raise ValueError(f"Restored {name} does not match the backup.")
    if "jobfinder.db" in manifest["databases"] and manifest.get("root"):
        _move_saved_paths(staging / "data" / "jobfinder.db", Path(manifest["root"]), target)
    settings = staging / SETTINGS
    try:
        options = json.loads(settings.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        options = {}
    if not isinstance(options, dict):
        options = {}
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({**options, "delivery": "preview"}, indent=2), encoding="utf-8")


def restore(backup: Path, target: Path) -> dict:
    """Never replace private files. Alerts stay in preview until the owner changes them.

    The preview setting moves first and the databases last. An interruption at
    any point therefore leaves no pending alert that could be sent.
    """
    backup, target = backup.expanduser().resolve(), target.expanduser().resolve()
    manifest = verify(backup)
    if occupied := _occupied(target):
        raise ValueError(f"{target} already has {occupied[0]}. Restore into a fresh checkout or folder.")
    target.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=STAGING, dir=target))
    moved = []
    try:
        _stage(backup, staging, target, manifest)
        names = [path.relative_to(staging).as_posix() for path in staging.rglob("*") if path.is_file()]
        for name in sorted(names, key=lambda name: (name != SETTINGS, name.endswith(".db"), name)):
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging / name, target / name)
            moved.append(target / name)
    except BaseException:
        for path in reversed(moved):  # Databases first, the preview setting last.
            path.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return manifest


def _summary(manifest):
    for name, info in manifest["databases"].items():
        print(f"  {name}: {len(info['rows'])} tables, {sum(info['rows'].values())} rows, "
              f"{info['broken_links']} broken links")
        if info["broken_links"]:
            print(f"  Warning: {name} had broken links when it was saved. Check its records after a restore.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("create", help="stop the monitor and dashboard first")
    cmd.add_argument("--to", type=Path, default=DEFAULT)
    commands.add_parser("verify").add_argument("backup", type=Path)
    cmd = commands.add_parser("restore", help="copy into a folder that has no RoleTrail data")
    cmd.add_argument("backup", type=Path)
    cmd.add_argument("--into", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            path = create(args.to)
            print(f"Backup saved and checked: {path}")
            _summary(verify(path))
            print(NOT_INCLUDED)
        elif args.command == "verify":
            manifest = verify(args.backup.expanduser().resolve())
            print(f"Backup is complete. Created {manifest['created']}.")
            _summary(manifest)
        else:
            _summary(restore(args.backup, args.into))
            print(f"Restored into {args.into}. Telegram alerts are set to preview.")
            print(NOT_INCLUDED)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"Backup command failed. {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
