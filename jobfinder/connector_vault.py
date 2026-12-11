"""Per-checkout, per-OS-user connector settings shared by the app and workers."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
import stat
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar

from . import database


KEYS = {
    "x": ("JOBFINDER_X_BEARER_TOKEN",),
    "instagram": ("JOBFINDER_INSTAGRAM_ACCESS_TOKEN", "JOBFINDER_INSTAGRAM_USER_ID"),
    "telegram": ("JOBFINDER_TELEGRAM_INTAKE_TOKEN", "JOBFINDER_TELEGRAM_OWNER_ID"),
    "telegram_alerts": ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"),
    "whatsapp": ("JF_WHATSAPP_TOKEN", "JF_WHATSAPP_PHONE_NUMBER_ID", "JF_WHATSAPP_OWNER_NUMBER",
                 "JF_WHATSAPP_TEMPLATE", "JF_WHATSAPP_TEMPLATE_LANG", "JF_WHATSAPP_GRAPH_VERSION"),
    "email": ("JF_SMTP_HOST", "JF_SMTP_PORT", "JF_SMTP_TLS", "JF_OWNER_EMAIL", "JF_SMTP_USER",
              "JF_SMTP_PASSWORD"),
    "notion": ("JF_NOTION_TOKEN", "JF_NOTION_DATA_SOURCE_ID"),
}
OWNER = {key: provider for provider, keys in KEYS.items() for key in keys}


def directory():
    root = Path(__file__).resolve().parent.parent
    checkout = hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()[:24]
    if os.name == "nt":
        user = Path(os.environ["LOCALAPPDATA"])
    else:
        user = Path.home() / ".local" / "share"
    return user / "RoleTrail" / checkout


_held = ContextVar("connector_transaction", default=None)
_remote_serialized = ContextVar("connector_remote_serialized", default=False)


@contextmanager
def serialized():
    """Keep account replacement and a short local receipt commit mutually exclusive."""
    if database.hosted():
        # The vault and app share one remote primary. Holding a vault write
        # transaction while committing a receipt on another connection would
        # deadlock SQLite's single writer. Use a committed ownership lock.
        with database.operation_lock("connector-settings"):
            marker = _remote_serialized.set(True)
            try:
                yield
            finally:
                _remote_serialized.reset(marker)
        return
    with connection(write=True) as db:
        marker = _held.set(db)
        try:
            yield
        finally:
            _held.reset(marker)


@contextmanager
def connection(*, write=False):
    if (active := _held.get()) is not None:
        yield active
        return
    if database.hosted():
        lock = (database.operation_lock("connector-settings")
                if write and not _remote_serialized.get() else nullcontext())
        with lock:
            db = database.connect("connector-vault", namespace="vault", read_only=not write)
            marker = _held.set(db) if write else None
            try:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                    _schema(db)
                yield db
                if write:
                    db.commit()
            finally:
                if marker is not None:
                    _held.reset(marker)
                db.close()
        return
    folder = directory()
    path = folder / "connections.sqlite3"
    if not write and not path.exists():
        yield None
        return
    if write:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink() or path.is_symlink():
        raise OSError("Unsafe connector settings location.")
    if os.name == "posix":
        meta = folder.stat()
        if meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise OSError("Connector folder requires owner-only access.")
    if write:
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
        os.close(fd)
    meta = path.stat()
    if not stat.S_ISREG(meta.st_mode) or (os.name == "posix" and
            (meta.st_uid != os.getuid() or meta.st_mode & 0o077)):
        raise OSError("Connector file requires owner-only access.")
    db = database.connect(path, read_only=not write, must_exist=True, timeout=5, namespace="vault")
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
            db.execute("PRAGMA secure_delete=ON")
            _schema(db)
        yield db
        if write:
            db.commit()
    finally:
        db.close()


def _schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS identity_key (id INTEGER PRIMARY KEY CHECK(id=1), value BLOB)")
    db.execute("CREATE TABLE IF NOT EXISTS accounts (provider TEXT PRIMARY KEY, settings BLOB)")
    db.execute("CREATE TABLE IF NOT EXISTS probes (provider TEXT PRIMARY KEY, ticket TEXT NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS checks (provider TEXT PRIMARY KEY,
               fingerprint TEXT NOT NULL, result TEXT NOT NULL, checked_at TEXT NOT NULL)""")


def _codec(raw, encrypt):
    """DPAPI uses the current Windows user. POSIX access is enforced at open."""
    if database.hosted():
        try:
            from cryptography.fernet import Fernet, InvalidToken
        except ImportError:
            raise OSError("Hosted connector settings require the cryptography package.") from None
        try:
            cipher = Fernet(os.environ.get("JF_CREDENTIALS_KEY", "").encode("ascii"))
            return cipher.encrypt(raw) if encrypt else cipher.decrypt(raw)
        except (ValueError, UnicodeError, InvalidToken, TypeError):
            raise OSError("Hosted connector settings require the correct JF_CREDENTIALS_KEY.") from None
    if os.name != "nt":
        return raw
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    buffer = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buffer, ctypes.c_void_p))
    result = Blob()
    library = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = library.CryptProtectData if encrypt else library.CryptUnprotectData
    operation.argtypes = (ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob))
    operation.restype = wintypes.BOOL
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Cannot access connector settings for this Windows user.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(result.data)


def _unpack(raw):
    try:
        values = json.loads(_codec(raw, False))
        if not isinstance(values, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in values.items()):
            raise ValueError
        return values
    except (UnicodeError, ValueError, TypeError, RecursionError):
        raise OSError("Invalid private connector settings.") from None


def _table(db, name):
    return db and db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?",
                             (database.table_name(name, "vault"),)).fetchone()


_snapshot = ContextVar("connector_snapshot", default=None)


@contextmanager
def snapshot(provider):
    """Pin the complete account while a worker reads settings for one operation."""
    with using(provider, account(provider)):
        yield


@contextmanager
def using(provider, values):
    """Apply exactly these credentials to the worker for the current call."""
    marker = _snapshot.set((provider, values))
    try:
        yield
    finally:
        _snapshot.reset(marker)


def account(provider):
    pinned = _snapshot.get()
    if pinned and pinned[0] == provider:
        return pinned[1]
    with connection() as db:
        row = _table(db, "accounts") and db.execute("SELECT settings FROM accounts WHERE provider=?", (provider,)).fetchone()
    return _unpack(row[0]) if row else None


@contextmanager
def unpinned():
    marker = _snapshot.set(None)
    try:
        yield
    finally:
        _snapshot.reset(marker)


def setting(key):
    provider = OWNER.get(key)
    if not provider:
        return None
    if database.hosted() and not (os.environ.get("TURSO_DATABASE_URL") and os.environ.get("TURSO_AUTH_TOKEN")):
        # Configuration may be imported to render a readiness error. Returning
        # no override here creates no files; every database operation still
        # rejects missing hosted credentials.
        return None
    values = account(provider)
    return values.get(key, "") if values is not None else None


def replace(provider, values):
    with connection(write=True) as db:
        if provider in {"telegram", "telegram_alerts"}:
            peer = "telegram" if provider == "telegram_alerts" else "telegram_alerts"
            row = db.execute("SELECT settings FROM accounts WHERE provider=?", (peer,)).fetchone()
            other_values = _unpack(row[0]) if row else os.environ
            if values[KEYS[provider][0]] == other_values.get(KEYS[peer][0]):
                raise ValueError("Choose separate Telegram bots for intake and alerts.")
        db.execute("INSERT OR REPLACE INTO accounts VALUES (?,?)", (provider, _codec(json.dumps(values).encode(), True)))
        db.execute("DELETE FROM checks WHERE provider=?", (provider,))
        db.execute("DELETE FROM probes WHERE provider=?", (provider,))


def forget(provider):
    with connection(write=True) as db:
        db.execute("DELETE FROM accounts WHERE provider=?", (provider,))
        db.execute("DELETE FROM checks WHERE provider=?", (provider,))
        db.execute("DELETE FROM probes WHERE provider=?", (provider,))


def receipt(provider, fingerprint):
    with connection() as db:
        return _table(db, "checks") and db.execute(
            "SELECT result,checked_at FROM checks WHERE provider=? AND fingerprint=?",
            (provider, fingerprint),
        ).fetchone()


def fingerprint(values, *, initialize=True):
    """Export an opaque account identity to the job database, never a password hash."""
    with connection() as db:
        row = _table(db, "identity_key") and db.execute("SELECT value FROM identity_key WHERE id=1").fetchone()
    if not row:
        if not initialize:
            return None
        with connection(write=True) as db:
            db.execute("INSERT OR IGNORE INTO identity_key VALUES (1, ?)", (_codec(secrets.token_bytes(32), True),))
            row = db.execute("SELECT value FROM identity_key WHERE id=1").fetchone()
    key = _codec(row[0], False)
    return hmac.new(key, json.dumps(values, sort_keys=True).encode(), hashlib.sha256).hexdigest()


def begin_probe(provider):
    ticket = secrets.token_urlsafe(18)
    with connection(write=True) as db:
        db.execute("INSERT OR REPLACE INTO probes VALUES (?,?)", (provider, ticket))
    return ticket


def record(provider, fingerprint, ticket, result, checked_at):
    with connection(write=True) as db:
        if not db.execute("DELETE FROM probes WHERE provider=? AND ticket=?", (provider, ticket)).rowcount:
            return
        db.execute("INSERT OR REPLACE INTO checks VALUES (?,?,?,?)",
                   (provider, fingerprint, result, checked_at))
