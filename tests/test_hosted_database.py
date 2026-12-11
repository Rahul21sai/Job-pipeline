"""Hosted storage contracts without contacting any private account."""
from contextlib import closing
import os
import sqlite3
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobfinder import collection, config, connections, connector_vault, database, store, watch


@pytest.fixture(autouse=True)
def local_by_default(monkeypatch):
    monkeypatch.delenv("JF_HOSTED", raising=False)
    monkeypatch.delenv("TURSO_DATABASE_URL", raising=False)
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("JF_CREDENTIALS_KEY", raising=False)
    store._HOSTED_SCHEMA_READY.clear()


@pytest.fixture
def hosted_db(monkeypatch, tmp_path):
    """Exercise real SQL, transactions and namespace isolation through the adapter."""
    path = tmp_path / "primary.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setenv("JF_HOSTED", "true")
    monkeypatch.setenv("TURSO_DATABASE_URL", "libsql://test.invalid")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "test-only")
    driver = SimpleNamespace(connect=lambda **kwargs: sqlite3.connect(path))
    real_import = database.importlib.import_module
    monkeypatch.setattr(database.importlib, "import_module",
                        lambda name: driver if name == "libsql" else real_import(name))
    return path


def test_local_ignores_remote_credentials_and_preserves_sqlite(tmp_path, monkeypatch):
    monkeypatch.setenv("TURSO_DATABASE_URL", "libsql://unused.invalid")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "unused")
    path = tmp_path / "local.db"
    with closing(database.connect(path)) as db:
        assert isinstance(db, sqlite3.Connection)
        db.execute("CREATE TABLE example(value)")
        db.execute("INSERT INTO example VALUES (7)")
        db.commit()
    with closing(database.connect(path, read_only=True)) as db:
        assert db.execute("SELECT value FROM example").fetchone() == (7,)
        with pytest.raises(sqlite3.OperationalError):
            db.execute("DELETE FROM example")


def test_hosted_missing_credentials_never_creates_local_file(tmp_path, monkeypatch):
    path = tmp_path / "missing" / "workspace.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setenv("JF_HOSTED", "1")
    database.prepare_parent(path)
    with pytest.raises(sqlite3.OperationalError, match="TURSO"):
        store.connect()
    with pytest.raises(sqlite3.OperationalError, match="TURSO"):
        database.exists(path)
    assert connector_vault.setting("JF_SMTP_PASSWORD") is None
    assert not path.parent.exists()


def test_remote_path_cannot_redirect_another_local_database(hosted_db, tmp_path):
    with pytest.raises(sqlite3.OperationalError, match="owner database"):
        database.connect(tmp_path / "another.db")


def test_adapter_rows_generators_transactions_and_triggers(hosted_db):
    with closing(database.connect(hosted_db)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE items(id INTEGER PRIMARY KEY, title TEXT UNIQUE, n INTEGER);
            CREATE TABLE events(value TEXT);
            CREATE TRIGGER added AFTER INSERT ON items BEGIN
                INSERT INTO events VALUES ('created; safely');
            END;
        """)
        cursor = db.executemany("INSERT INTO items(title,n) VALUES (?,?)",
                                ((title, n) for title, n in [('one', 1), ('two', 2**60 + 3)]))
        assert cursor.rowcount == 2
        assert db.in_transaction
        db.commit()
        cursor = db.execute("SELECT id,title,n FROM items ORDER BY id")
        first = cursor.fetchone()
        assert first[0] == first['ID'] == 1
        assert tuple(first) == (1, 'one', 1)
        assert dict(first) == {'id': 1, 'title': 'one', 'n': 1}
        assert cursor.fetchmany(1)[0]['n'] == 2**60 + 3
        assert cursor.fetchall() == []
        assert cursor.fetchone() is None  # Native fetches must not restart after EOF.
        assert db.execute("SELECT count(*) FROM events").fetchone()[0] == 2
        with pytest.raises(sqlite3.IntegrityError):
            with db:
                db.execute("INSERT INTO items(title) VALUES ('rollback')")
                db.execute("INSERT INTO items(title) VALUES ('one')")
        assert db.execute("SELECT count(*) FROM items").fetchone()[0] == 2
        with pytest.raises(sqlite3.Error):
            db.executescript("THIS IS NOT SQL;")


def test_sidecar_namespaces_and_sql_literals_do_not_collide(hosted_db):
    with closing(database.connect(hosted_db)) as db:
        db.executescript("CREATE TABLE accounts(value); INSERT INTO accounts VALUES ('owner');")
    with closing(database.connect("vault", namespace="vault")) as db:
        db.executescript('CREATE TABLE "accounts"(value); -- accounts remain a comment\n')
        db.execute("INSERT INTO accounts VALUES (?)", ('accounts',))
        db.commit()
        assert db.execute("SELECT value FROM accounts").fetchone() == ('accounts',)
    with closing(database.connect(hosted_db)) as db:
        assert db.execute("SELECT value FROM accounts").fetchone() == ('owner',)
        assert db.execute("SELECT value FROM jf_vault_accounts").fetchone() == ('accounts',)
    with closing(database.connect("watch", namespace="watch")) as db:
        watch._init(db)
    with closing(database.connect(hosted_db)) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='jf_watch_priority_posts'").fetchone()


def test_hosted_read_only_rejects_writes(hosted_db):
    with closing(database.connect(hosted_db)) as db:
        db.execute("CREATE TABLE sample(value)")
    with closing(database.connect(hosted_db, read_only=True)) as db:
        db.execute("BEGIN")
        assert db.execute("SELECT * FROM sample").fetchall() == []
        db.execute("PRAGMA foreign_keys=ON")
        for sql in ("INSERT INTO sample VALUES (1)", "PRAGMA writable_schema=ON", "DROP TABLE sample"):
            with pytest.raises(sqlite3.OperationalError, match="read-only"):
                db.execute(sql)


def test_hosted_store_initializes_once_but_failed_migration_retries(hosted_db, monkeypatch):
    migrate = store._migrate
    calls = []

    def failing_once(db):
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("test failure")
        migrate(db)

    monkeypatch.setattr(store, "_migrate", failing_once)
    with pytest.raises(sqlite3.OperationalError, match="test failure"):
        store.connect()
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
    assert len(calls) == 2


def test_hosted_collection_uses_primary_without_local_file_probe(hosted_db):
    collection.configure("boards", True, path=hosted_db, now=100)
    state = collection.status(hosted_db)
    assert state['schedules'][0]['enabled'] is True
    assert database.exists(hosted_db)


def test_scheduled_boards_use_bounded_hosted_collector(monkeypatch):
    from jobfinder import hosted_collection, workbench
    monkeypatch.setenv("JF_HOSTED", "1")
    monkeypatch.setattr(hosted_collection, "run_scan",
                        lambda: {"scan_state": "partial", "unique": 7, "new": 3})
    monkeypatch.setattr(workbench, "reserve_scan", lambda: pytest.fail("legacy sweep reserved"))
    assert collection._boards() == collection.Batch("partial", received=7, added=3)


def test_cross_connection_lock_rejects_overlap_and_checks_owner(hosted_db):
    with database.operation_lock("sync") as owner:
        with pytest.raises(sqlite3.OperationalError, match="owns this lock"):
            with database.operation_lock("sync"):
                pytest.fail("overlapping worker acquired lock")
        assert not database.release_operation_lock("sync", "another-owner")
    with database.operation_lock("sync") as next_owner:
        assert next_owner != owner
    with connections._run_lock(hosted_db, "Notion"):
        with pytest.raises(connections.IntegrationError):
            with connections._run_lock(hosted_db, "Notion"):
                pytest.fail("overlapping provider operation")


def test_hosted_vault_encrypts_and_identity_guard_does_not_lock_primary(hosted_db, monkeypatch):
    fernet = pytest.importorskip("cryptography.fernet")
    monkeypatch.setenv("JF_CREDENTIALS_KEY", fernet.Fernet.generate_key().decode())
    connector_vault.replace("x", {"JOBFINDER_X_BEARER_TOKEN": "private-test-token"})
    assert connector_vault.account('x') == {"JOBFINDER_X_BEARER_TOKEN": "private-test-token"}
    with closing(database.connect(hosted_db)) as db:
        raw = db.execute("SELECT settings FROM jf_vault_accounts").fetchone()[0]
        assert b"private-test-token" not in raw
    with connector_vault.serialized():
        assert connector_vault.setting("JOBFINDER_X_BEARER_TOKEN") == "private-test-token"
        with store.session() as db:
            db.execute("CREATE TABLE IF NOT EXISTS receipt(id INTEGER)")
            db.execute("INSERT INTO receipt VALUES (1)")
    monkeypatch.setenv("JF_CREDENTIALS_KEY", fernet.Fernet.generate_key().decode())
    with pytest.raises(OSError, match="JF_CREDENTIALS_KEY"):
        connector_vault.account('x')


def test_driver_errors_use_sqlite_types_and_hide_private_details():
    def fail(message):
        raise ValueError(message)
    with pytest.raises(sqlite3.IntegrityError):
        database._call(fail, "SQLITE_CONSTRAINT_UNIQUE: private-value")
    with pytest.raises(sqlite3.OperationalError) as failure:
        database._call(fail, "transport failed https://token@private.invalid")
    assert "token" not in str(failure.value)


def test_pinned_native_driver_contract_without_network():
    libsql = pytest.importorskip("libsql")
    with closing(database.Connection(libsql.connect(":memory:"))) as db:
        db.row_factory = sqlite3.Row
        db.executescript("CREATE TABLE native(id INTEGER PRIMARY KEY, value INTEGER UNIQUE);")
        cursor = db.execute("INSERT INTO native(value) VALUES (?)", (2**60 + 3,))
        assert cursor.lastrowid == 1
        assert cursor.rowcount == 1
        db.commit()
        assert db.execute("SELECT value FROM native").fetchone()['value'] == 2**60 + 3
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO native(value) VALUES (?)", (2**60 + 3,))
        db.rollback()
        with pytest.raises(sqlite3.OperationalError):
            db.executescript("INVALID SQL;")


def test_native_driver_runs_app_schema_identity_and_tracker_trigger(tmp_path, monkeypatch):
    libsql = pytest.importorskip("libsql")
    from jobfinder import tracker
    from jobfinder.discover.base import JobPosting
    path = tmp_path / "native.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setenv("JF_HOSTED", "true")
    monkeypatch.setenv("TURSO_DATABASE_URL", "libsql://test.invalid")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "test-only")
    driver = SimpleNamespace(connect=lambda **kwargs: libsql.connect(str(path)))
    real_import = database.importlib.import_module
    monkeypatch.setattr(database.importlib, "import_module",
                        lambda name: driver if name == "libsql" else real_import(name))
    posting = JobPosting(source="greenhouse:example", company="Example",
                         title="Backend Engineer", location="India",
                         url="https://example.com/jobs/1", description="Python APIs")
    with tracker.session(write=True) as db:
        saved, prior = store.save_discovered_job(db, posting)
        assert prior is None
        job_id = saved['id']
        application = store.record_application(db, job_id=job_id, company="Example", role=posting.title)
    with tracker.session(write=True) as db:
        saved, prior = store.save_discovered_job(db, posting)
        assert saved['id'] == job_id and prior is not None
        db.execute("UPDATE applications SET outcome='interview' WHERE id=?", (application,))
    with tracker.session() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
        assert db.execute("SELECT detail FROM tracker_history WHERE app=?", (application,)).fetchone()[0] == 'prepared → interview'


@pytest.mark.skipif(not os.environ.get("JF_TEST_TURSO_DATABASE_URL"), reason="explicit disposable Turso test database required")
def test_remote_commit_visible_to_another_connection(monkeypatch, tmp_path):
    # Never reuse application credentials implicitly. This test writes only a
    # uniquely named temporary table in an explicitly supplied test database.
    monkeypatch.setenv("JF_HOSTED", "1")
    monkeypatch.setenv("TURSO_DATABASE_URL", os.environ['JF_TEST_TURSO_DATABASE_URL'])
    monkeypatch.setenv("TURSO_AUTH_TOKEN", os.environ['JF_TEST_TURSO_AUTH_TOKEN'])
    path = tmp_path / "remote-marker.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    name = "jf_test_" + uuid4().hex
    with closing(database.connect(path)) as first, closing(database.connect(path)) as second:
        try:
            first.execute(f"CREATE TABLE {name}(value INTEGER)")
            first.execute(f"INSERT INTO {name} VALUES (?)", (2**60 + 3,))
            first.commit()
            assert second.execute(f"SELECT value FROM {name}").fetchone() == (2**60 + 3,)
            with pytest.raises(RuntimeError):
                with first:
                    first.execute(f"INSERT INTO {name} VALUES (2)")
                    raise RuntimeError('rollback')
            assert second.execute(f"SELECT count(*) FROM {name}").fetchone() == (1,)
        finally:
            first.execute(f"DROP TABLE IF EXISTS {name}")
            first.commit()
    assert not path.exists()
