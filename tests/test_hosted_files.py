"""Hosted artifacts remain private, durable and verifiable across worker lifetimes."""
from contextlib import contextmanager
import hashlib
import sqlite3
from types import SimpleNamespace

import pytest

from jobfinder import hosted_files as files, store, tailor, tracker
from jobfinder.profile import Profile


class MemoryBlob:
    def __init__(self):
        self.data = {}
        self.reads = []
        self.puts = []

    def put_blob(self, key, data, **options):
        assert options["access"] == "private"
        assert options["allow_overwrite"] is False
        assert options["add_random_suffix"] is False
        assert key not in self.data
        self.data[key] = data
        self.puts.append(key)
        return SimpleNamespace(pathname=key)

    @contextmanager
    def stream_blob(self, key, **options):
        assert options == {"access": "private"}
        self.reads.append(key)
        data = self.data[key]
        yield iter([data[:3], data[3:]])


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    path = tmp_path / "durable.db"

    @contextmanager
    def session():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setenv("JF_HOSTED", "1")
    monkeypatch.setattr(store, "session", session)
    blob = MemoryBlob()
    monkeypatch.setattr(files, "_blob", lambda: blob)
    return blob, session


def test_immutable_artifact_survives_cache_loss_and_new_connection(hosted, tmp_path):
    blob, _ = hosted
    path = tmp_path / "résumé.pdf"
    first = b"%PDF-first private version"
    path.write_bytes(first)
    ref = files.save_artifact(path)
    path.write_bytes(b"%PDF-second private version")
    second_ref = files.save_artifact(path)
    path.unlink()
    assert ref != second_ref
    assert files.is_artifact_ref(ref)
    assert files.read_artifact(ref).data == first
    assert files.read_artifact(second_ref).data == b"%PDF-second private version"
    assert files.read_artifact(ref).filename == "r_sum_.pdf"
    assert files.read_artifact(ref).content_type == "application/pdf"
    assert len(blob.puts) == 2


@pytest.mark.parametrize("reference", [
    "https://attacker.example/private", "blob:https://attacker.example/secret",
    "blob:roletrail/artifacts/" + "a" * 32 + "/../../secret",
    "blob:roletrail/artifacts/" + "a" * 32 + "/resume.pdf?token=x",
])
def test_untrusted_keys_never_become_network_requests(hosted, reference):
    blob, _ = hosted
    with pytest.raises(files.ArtifactError, match="invalid"):
        files.read_artifact(reference)
    assert blob.reads == []


def test_unknown_valid_key_is_not_fetched(hosted):
    blob, _ = hosted
    with pytest.raises(FileNotFoundError):
        files.read_artifact("blob:roletrail/artifacts/" + "a" * 32 + "/resume.pdf")
    assert blob.reads == []


def test_download_validates_size_and_digest(hosted, tmp_path):
    blob, _ = hosted
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-original")
    ref = files.save_artifact(path)
    key = ref.removeprefix("blob:")
    blob.data[key] = b"%PDF-replaced"
    with pytest.raises(files.ArtifactError, match="saved content"):
        files.read_artifact(ref)
    blob.data[key] = b"X" * 100
    with pytest.raises(files.ArtifactError, match="size limit"):
        files.read_artifact(ref, max_bytes=50)


def test_upload_failure_does_not_record_success_or_expose_provider_details(hosted, tmp_path, monkeypatch):
    blob, session = hosted
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-content")

    def fail(*args, **kwargs):
        raise RuntimeError("provider returned credential=PRIVATE")

    monkeypatch.setattr(blob, "put_blob", fail)
    with pytest.raises(files.ArtifactError) as exc:
        files.save_artifact(path)
    assert "PRIVATE" not in str(exc.value)
    with session() as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='hosted_artifacts'").fetchone()


def test_successful_upload_without_database_commit_never_returns_reference(hosted, tmp_path, monkeypatch):
    blob, _ = hosted
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-content")

    @contextmanager
    def broken_session():
        raise sqlite3.OperationalError("database unavailable")
        yield

    monkeypatch.setattr(store, "session", broken_session)
    with pytest.raises(files.ArtifactError, match="could not be recorded"):
        files.save_artifact(path)
    assert len(blob.puts) == 1


def test_hosted_tailor_replaces_paths_only_after_durable_checkpoints(hosted, monkeypatch):
    observed = {}

    def pipeline(profile, jd, company, role, *, output_dir, _artifact_sink, **options):
        from pathlib import Path
        path = Path(output_dir) / "draft.tex"
        observed["path"] = path
        path.write_text("private draft", encoding="utf-8")
        _artifact_sink(str(path))
        return tailor.TailorResult(company, role, tex_path=str(path))

    monkeypatch.setattr(tailor, "_run", pipeline)
    result = tailor.run(Profile(), "JD", "Company", "Engineer", quiet=True)
    assert not observed["path"].exists()
    assert files.read_artifact(result.tex_path).data == b"private draft"


def test_rejected_hosted_draft_keeps_guards_and_durable_source(hosted, monkeypatch):
    def pipeline(profile, jd, company, role, *, output_dir, _artifact_sink, **options):
        from pathlib import Path
        path = Path(output_dir) / "blocked.tex"
        path.write_text("rejected draft", encoding="utf-8")
        _artifact_sink(str(path))
        raise tailor.TailorAborted(f"Blocked; source {path}", tex_path=str(path))

    monkeypatch.setattr(tailor, "_run", pipeline)
    with pytest.raises(tailor.TailorAborted) as raised:
        tailor.run(Profile(), "JD", "Company", "Engineer")
    error = raised.value
    assert files.is_artifact_ref(error.tex_path)
    assert error.tex_path in str(error)
    assert files.read_artifact(error.tex_path).data == b"rejected draft"


def test_hosted_tailor_does_not_report_success_after_storage_failure(hosted, monkeypatch):
    def pipeline(profile, jd, company, role, *, output_dir, _artifact_sink, **options):
        from pathlib import Path
        path = Path(output_dir) / "draft.tex"
        path.write_text("private draft", encoding="utf-8")
        return tailor.TailorResult(company, role, tex_path=str(path))

    def fail(path):
        raise files.ArtifactError("unavailable")

    monkeypatch.setattr(tailor, "_run", pipeline)
    monkeypatch.setattr(files, "save_artifact", fail)
    with pytest.raises(files.ArtifactError):
        tailor.run(Profile(), "JD", "Company", "Engineer")


def test_compile_failure_publishes_failed_source_and_preserves_error_details(hosted, monkeypatch):
    observed = {}

    def pipeline(profile, jd, company, role, *, output_dir, _artifact_sink, **options):
        from pathlib import Path
        metadata = Path(output_dir) / "metadata.json"
        metadata.write_text('{"subject":"Saved metadata"}', encoding="utf-8")
        _artifact_sink(str(metadata))
        failed = Path(output_dir) / "resume_FAILED.tex"
        failed.write_text("uncompiled source", encoding="utf-8")
        observed["failed"] = failed
        raise tailor.compiler.CompileError(
            f"Compile failed. Source kept at {failed}",
            log_tail="Undefined control sequence", tex_path=str(failed),
        )

    monkeypatch.setattr(tailor, "_run", pipeline)
    with pytest.raises(tailor.compiler.CompileError) as raised:
        tailor.run(Profile(), "JD", "Company", "Engineer")
    error = raised.value
    assert not observed["failed"].exists()
    assert error.log_tail == "Undefined control sequence"
    assert files.is_artifact_ref(error.tex_path)
    assert error.tex_path in str(error)
    assert str(observed["failed"]) not in str(error)
    assert files.read_artifact(error.tex_path).data == b"uncompiled source"
    blob, _ = hosted
    assert b'{"subject":"Saved metadata"}' in blob.data.values()


def test_prepared_hosted_pdf_snapshot_uses_recorded_blob_not_cache(hosted, tmp_path):
    _, session = hosted
    path = tmp_path / "resume.pdf"
    content = b"%PDF-1.4\nprivate resume"
    path.write_bytes(content)
    ref = files.save_artifact(path)
    path.unlink()
    with session() as conn:
        conn.executescript(store.SCHEMA)
        store._migrate(conn)
        conn.executescript(tracker._SCHEMA)
        app = store.record_application(conn, company="Company", role="Engineer", pdf_path=ref)
        tracker.record_sent(conn, app, at="2025-01-01T12:00:00Z", channel="careers_page")
        row = tracker.row(conn, app)
        assert row["resume_sha256"] == hashlib.sha256(content).hexdigest()
        assert conn.execute("SELECT content FROM tracker_files WHERE sha=?", (row["resume_sha256"],)).fetchone()[0] == content
