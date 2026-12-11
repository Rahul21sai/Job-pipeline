"""Private, immutable hosted artifacts; temporary files are never the source of truth."""
from __future__ import annotations

import hashlib
import mimetypes
import os
import re
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from . import store

MAX_ARTIFACT_BYTES = 20 * 1024 * 1024
_REF = re.compile(r"^blob:(roletrail/artifacts/[0-9a-f]{32}/[A-Za-z0-9][A-Za-z0-9_.-]{0,180})$")
_TABLE = """CREATE TABLE IF NOT EXISTS hosted_artifacts (
    reference TEXT PRIMARY KEY, pathname TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL, content_type TEXT NOT NULL,
    size INTEGER NOT NULL, sha256 TEXT NOT NULL, created_at TEXT NOT NULL
)"""


class ArtifactError(OSError):
    """A private artifact could not be stored or verified."""


@dataclass(frozen=True)
class Artifact:
    data: bytes
    filename: str
    content_type: str


def hosted() -> bool:
    return os.environ.get("JF_HOSTED", "").strip().lower() in {"1", "true", "yes"}


def is_artifact_ref(value: object) -> bool:
    return isinstance(value, str) and _REF.fullmatch(value) is not None


def _blob():
    if not hosted():
        raise ArtifactError("Hosted artifact storage is not enabled.")
    if not (os.environ.get("BLOB_STORE_ID") or os.environ.get("BLOB_READ_WRITE_TOKEN")):
        raise ArtifactError("Connect a private Vercel Blob store before saving artifacts.")
    try:
        from vercel.blob import sync as blob
    except ImportError:
        raise ArtifactError("The hosted file storage dependency is unavailable.") from None
    return blob


def _filename(path: Path) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]", "_", path.name)
    value = value.lstrip("._-")[:181]
    return value or "artifact"


def save_artifact(path: str | Path) -> str:
    """Persist one file, then record its verified identity before returning a reference.

    Each upload has a new immutable key. A failed database commit can leave an
    unreferenced private blob, but never advertises a file as durably saved.
    """
    path = Path(path)
    try:
        with path.open("rb") as source:
            data = source.read(MAX_ARTIFACT_BYTES + 1)
    except OSError:
        raise ArtifactError("The generated artifact could not be read.") from None
    if len(data) > MAX_ARTIFACT_BYTES:
        raise ArtifactError("The generated artifact exceeds the hosted storage limit.")
    filename = _filename(path)
    key = f"roletrail/artifacts/{uuid4().hex}/{filename}"
    reference = f"blob:{key}"
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    blob = _blob()
    try:
        uploaded = blob.put_blob(
            key, data, access="private", content_type=mime,
            add_random_suffix=False, allow_overwrite=False,
        )
        if uploaded.pathname != key:
            raise ArtifactError("The private store returned an unexpected artifact identity.")
    except ArtifactError:
        raise
    except Exception:
        raise ArtifactError("The artifact could not be saved to private storage. Try again.") from None
    try:
        with store.session() as conn:
            conn.execute(_TABLE)
            conn.execute(
                "INSERT INTO hosted_artifacts VALUES(?,?,?,?,?,?,?)",
                (reference, key, filename, mime, len(data), hashlib.sha256(data).hexdigest(), store.now()),
            )
    except Exception:
        raise ArtifactError("The artifact upload could not be recorded. Try again.") from None
    return reference


def read_artifact(reference: str, *, max_bytes: int = MAX_ARTIFACT_BYTES, conn=None) -> Artifact:
    """Read only recorded private keys, cap the download, and verify its content."""
    if not is_artifact_ref(reference):
        raise ArtifactError("The artifact reference is invalid.")
    if not isinstance(max_bytes, int) or not 0 < max_bytes <= MAX_ARTIFACT_BYTES:
        raise ValueError("Choose a valid artifact size limit.")
    with (store.session() if conn is None else nullcontext(conn)) as db:
        db.execute(_TABLE)
        row = db.execute("SELECT * FROM hosted_artifacts WHERE reference=?", (reference,)).fetchone()
    if row is None:
        raise FileNotFoundError("The private artifact was not found.")
    if row["pathname"] != reference.removeprefix("blob:"):
        raise ArtifactError("The stored artifact identity is invalid.")
    if not 0 <= row["size"] <= max_bytes:
        raise ArtifactError("The private artifact exceeds the requested size limit.")
    blob = _blob()
    try:
        data = bytearray()
        with blob.stream_blob(row["pathname"], access="private") as download:
            for chunk in download:
                if len(data) + len(chunk) > max_bytes:
                    raise ArtifactError("The private artifact exceeds the requested size limit.")
                data.extend(chunk)
    except ArtifactError:
        raise
    except Exception:
        raise ArtifactError("The private artifact could not be downloaded. Try again.") from None
    if len(data) != row["size"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise ArtifactError("The private artifact did not match its saved content.")
    return Artifact(bytes(data), row["filename"], row["content_type"])
