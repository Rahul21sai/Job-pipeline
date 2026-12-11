"""Hosted status and ZIP previews read the shared DB, never worker-file existence."""

import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import sqlite3
from types import SimpleNamespace
import zipfile

import pytest

from jobfinder import config, connections, database, hosted_state, leads, private_pack, source_status, store, workbench


@pytest.fixture
def remote(monkeypatch, tmp_path):
    physical = tmp_path / "remote-primary.db"
    logical = tmp_path / "absent-worker-cache" / "owner.db"
    statements = []

    def connect(**_options):
        conn = sqlite3.connect(physical)
        conn.set_trace_callback(statements.append)
        return conn

    driver = SimpleNamespace(connect=connect)
    original = database.importlib.import_module
    monkeypatch.setattr(database.importlib, "import_module",
                        lambda name: driver if name == "libsql" else original(name))
    monkeypatch.setattr(config, "DB_PATH", logical)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setenv("JF_HOSTED", "1")
    monkeypatch.setenv("TURSO_DATABASE_URL", "libsql://fixture.invalid")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "test-only-fixture")
    monkeypatch.setenv("JF_DIGEST_TZ", "Asia/Kolkata")
    store._HOSTED_SCHEMA_READY.clear()
    yield physical, logical, statements
    store._HOSTED_SCHEMA_READY.clear()


def _readonly(statements):
    assert statements
    assert all(sql.lstrip().upper().startswith(("SELECT", "BEGIN", "ROLLBACK", "PRAGMA"))
               for sql in statements)


def test_hosted_overview_reads_saved_receipts_and_only_active_boards(remote, monkeypatch):
    physical, logical, statements = remote
    with store.session() as conn:
        workbench.prepare(conn)
        conn.execute("""INSERT INTO workbench_runs(started,finished,scan_state,successful,failures)
                        VALUES('2026-12-01','2026-12-01','ok',3,0)""")
        leads.add_signal(conn, kind="social", title="Private title", source="Private source",
                         url="https://x.com/owner/status/123456")
    monkeypatch.setattr(source_status, "_intake", lambda: {})
    monkeypatch.setattr(connections, "connection_status", lambda _: {
        "email": {"state": "off"}, "whatsapp": {"state": "off"},
    })
    before = physical.read_bytes()
    statements.clear()
    data = json.loads(source_status.overview().body)
    assert data["board_count"] == 3
    assert {b["id"]: b["count"] for b in data["boards"]} == {"greenhouse": 2, "ashby": 1}
    assert data["scan"]["last_success"]["successful"] == 3
    assert data["research"]["total"] == 1
    assert not data["history_unavailable"]
    assert not logical.parent.exists()
    assert physical.read_bytes() == before
    _readonly(statements)


def test_hosted_digest_reads_jobs_and_saved_preferences_without_initialization(remote):
    physical, logical, statements = remote
    now = datetime.now(timezone.utc)
    stamp = (now - timedelta(hours=1)).isoformat(timespec="seconds")
    with store.session() as conn:
        conn.execute("""INSERT INTO jobs(fingerprint,source,company,title,eligibility,
                        assessed_at,first_seen,last_seen) VALUES('job','greenhouse','Example',
                        'Backend Engineer','eligible',?,?,?)""", (stamp, stamp, stamp))
    hosted_state.write("search_preferences", {"target_titles": ["Backend Engineer"]})
    before = physical.read_bytes()
    statements.clear()
    data = source_status._preview(logical, now)
    assert data["eligible"] == 1
    assert data["email"] == data["telegram"] == {"eligible": 1, "review": 0}
    assert not logical.parent.exists()
    assert physical.read_bytes() == before
    _readonly(statements)


def _archive(tmp_path, *, changed=False):
    companies = io.StringIO(newline="")
    writer = csv.writer(companies)
    writer.writerow(["company"])
    writer.writerow(["Example"])
    opening = io.StringIO(newline="")
    writer = csv.writer(opening)
    writer.writerow(["company", "title", "official_url", "posting_id", "source_seen_at", "location"])
    writer.writerow(["Example", "Backend Engineer", "https://example.test/careers", "A",
                     "2026-12-02" if changed else "2026-12-01", "Bengaluru"])
    writer.writerow(["Example", "AI Engineer", "https://example.test/careers", "B", "2026-12-01", "Bengaluru"])
    path = tmp_path / ("updated.zip" if changed else "first.zip")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(private_pack.WATCHLIST, companies.getvalue())
        archive.writestr(private_pack.OPENINGS, opening.getvalue())
    return path


def test_hosted_zip_preview_dedupes_and_updates_without_touching_primary(remote, tmp_path):
    physical, logical, statements = remote
    original = _archive(tmp_path)
    committed = private_pack.import_pack(original, commit=True)
    assert committed["opening_evidence"]["added"] == 2
    with store.session() as conn:
        leads.import_companies(conn, b"company\nUnrelated Private Employer\n")
        leads.add_signal(conn, kind="social", title="Unrelated private note", url="https://example.test/secret")
    before = hashlib.sha256(physical.read_bytes()).digest()
    statements.clear()
    preview = private_pack.import_pack(original)
    assert preview["companies"] == {"added": 0, "existing": 1, "skipped": 0}
    assert preview["opening_evidence"]["existing"] == 2
    assert preview["opening_evidence"]["shared_pages"] == 1
    assert hashlib.sha256(physical.read_bytes()).digest() == before
    assert not logical.parent.exists()
    _readonly(statements)
    selected = " ".join(statements)
    assert "json_each" in selected
    assert "Unrelated Private Employer" not in selected
    assert all(word not in selected for word in ("applications", "resume_versions", "jf_vault_accounts"))
    changed = _archive(tmp_path, changed=True)
    changed_preview = private_pack.import_pack(changed)
    assert changed_preview["opening_evidence"]["updated"] == 1
    assert changed_preview["opening_evidence"]["existing"] == 1
    assert hashlib.sha256(physical.read_bytes()).digest() == before
    changed_commit = private_pack.import_pack(changed, commit=True)
    assert changed_commit["opening_evidence"] == changed_preview["opening_evidence"]


def test_hosted_zip_preview_storage_failure_or_limit_never_returns_false_new_counts(remote, tmp_path, monkeypatch):
    path = _archive(tmp_path)
    private_pack.import_pack(path, commit=True)
    monkeypatch.setattr(private_pack, "MAX_PREVIEW_EXISTING", 0)
    with pytest.raises(private_pack.PackError, match="smaller batches"):
        private_pack.import_pack(path)

    def unavailable(*_args, **_kwargs):
        raise sqlite3.OperationalError("fixture storage unavailable")

    monkeypatch.setattr(database, "connect", unavailable)
    with pytest.raises(sqlite3.OperationalError):
        private_pack.import_pack(path)


def test_hosted_read_missing_settings_is_read_only(remote):
    physical, logical, statements = remote
    sqlite3.connect(physical).close()
    statements.clear()
    assert hosted_state.read("search_preferences", {}) == {}
    assert not logical.parent.exists()
    _readonly(statements)
