"""Cross-instance private settings and review state, with an isolated SQL store."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
from starlette.requests import Request

from jobfinder import config, database, hosted_state, intake_web, leads, onboarding, profile, resume_workspace, store
from jobfinder.hosted_access import require_owner
from jobfinder.inbox_sources import Signal


@pytest.fixture
def durable(monkeypatch, tmp_path):
    path = tmp_path / "remote-fixture.db"
    sqlite3.connect(path).close()

    @contextmanager
    def session(*_args, **_kwargs):
        conn = sqlite3.connect(path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setattr(store, "session", session)
    def readonly(_path, **options):
        assert options == {"read_only": True, "must_exist": True}
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)

    monkeypatch.setattr(database, "connect", readonly)
    monkeypatch.setenv("JF_HOSTED", "1")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", path)
    return path


def test_preferences_persist_without_worker_files_and_atomic_merges(durable, tmp_path):
    missing_file = tmp_path / "private" / "search-profile.json"
    onboarding._save(missing_file, {"target_titles": ["Backend Engineer"], "unrelated": "keep"})
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(profile.save_hosted_preferences, update) for update in (
            {"locations": ["Bengaluru", "Remote"]}, {"skills": ["Python"]},
        )]
        for future in futures:
            future.result()
    # Every call creates a fresh DB connection. A new process needs no cache file.
    assert profile.read_search_preferences(missing_file) == {
        "target_titles": ["Backend Engineer"], "locations": ["Bengaluru", "Remote"],
        "skills": ["Python"], "unrelated": "keep",
    }
    assert not missing_file.exists()
    assert not missing_file.parent.exists()


def test_large_or_corrupt_settings_do_not_silently_reset(durable, tmp_path):
    hosted_state.write("search_preferences", {"skills": ["Python"]})
    with pytest.raises(ValueError, match="limit"):
        hosted_state.write("search_preferences", {"unexpected": "a" * 270_000})
    assert hosted_state.read("search_preferences") == {"skills": ["Python"]}
    with store.session() as conn:
        conn.execute("UPDATE hosted_owner_state SET payload='invalid-json'")
    with pytest.raises(ValueError):
        profile.read_search_preferences(tmp_path / "absent")


def test_hosted_master_never_falls_back_to_a_deployment_file(durable, tmp_path):
    local = tmp_path / "resume.tex"
    local.write_text("unrelated local file")
    with pytest.raises(FileNotFoundError, match="No LaTeX master"):
        _ = profile.Profile(master_tex_path=str(local)).master_tex
    hosted_state.write("master_resume_tex", r"\documentclass{article}\begin{document}Owner\end{document}")
    assert "Owner" in profile.Profile(master_tex_path=str(local)).master_tex


ORIGIN = "https://roletrail.example"
TOKEN = "T" * 32
ITEMS = (Signal("LinkedIn", "https://www.linkedin.com/jobs/view/123456/", "other"),)


def test_preview_survives_process_memory_loss_and_has_single_atomic_consumer(durable, monkeypatch):
    intake_web._persist_preview(TOKEN, ORIGIN, "links", ITEMS)
    monkeypatch.setattr(intake_web, "_pending", intake_web.OrderedDict())
    selection = intake_web.Selection(token=TOKEN, indices=[0])

    def save_once():
        try:
            return intake_web._save(selection, ORIGIN)
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: save_once(), range(2)))
    assert {"added": 1, "skipped": 0} in results
    assert 409 in results
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM research_signals").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM hosted_intake_previews").fetchone()[0] == 0


def test_expiration_origin_and_selection_validation_preserve_review_scope(durable, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(intake_web, "time", lambda: clock[0])
    intake_web._persist_preview(TOKEN, ORIGIN, "linkedin", ITEMS)
    with store.session() as conn:
        row = conn.execute("SELECT * FROM hosted_intake_previews").fetchone()
        assert row["token_hash"] == hashlib.sha256(TOKEN.encode()).hexdigest()
        assert json.loads(row["items_json"]) == [{"platform": "LinkedIn", "url": ITEMS[0].url, "kind": "other"}]
        assert TOKEN not in tuple(row)
    selection = intake_web.Selection(token=TOKEN, indices=[0])
    with pytest.raises(HTTPException) as wrong_origin:
        intake_web._save(selection, "https://different.example")
    assert wrong_origin.value.status_code == 409
    with pytest.raises(HTTPException) as invalid:
        intake_web._save(intake_web.Selection(token=TOKEN, indices=[0, 0]), ORIGIN)
    assert invalid.value.status_code == 422
    clock[0] += intake_web._PREVIEW_TTL
    with pytest.raises(HTTPException) as expired:
        intake_web._save(selection, ORIGIN)
    assert expired.value.status_code == 409


def test_failed_save_rolls_back_token_consumption_and_partial_links(durable, monkeypatch):
    second = Signal("X", "https://x.com/i/web/status/1874162", "social")
    intake_web._persist_preview(TOKEN, ORIGIN, "links", ITEMS + (second,))
    original = leads.add_signal

    def fail_second(conn, **kwargs):
        if kwargs["url"] == second.url:
            raise sqlite3.DatabaseError("private failure detail")
        return original(conn, **kwargs)

    monkeypatch.setattr(leads, "add_signal", fail_second)
    selection = intake_web.Selection(token=TOKEN, indices=[0, 1])
    with pytest.raises(HTTPException) as failed:
        intake_web._save(selection, ORIGIN)
    assert failed.value.status_code == 503
    assert "private failure" not in failed.value.detail
    monkeypatch.setattr(leads, "add_signal", original)
    assert intake_web._save(selection, ORIGIN) == {"added": 2, "skipped": 0}


def test_preview_limit_evicts_oldest_without_process_memory(durable, monkeypatch):
    monkeypatch.setattr(intake_web, "_PREVIEW_LIMIT", 1)
    intake_web._persist_preview(TOKEN, ORIGIN, "links", ITEMS)
    next_token = "U" * 32
    intake_web._persist_preview(next_token, ORIGIN, "links", ITEMS)
    with pytest.raises(HTTPException) as evicted:
        intake_web._save(intake_web.Selection(token=TOKEN, indices=[0]), ORIGIN)
    assert evicted.value.status_code == 409
    assert intake_web._save(intake_web.Selection(token=next_token, indices=[0]), ORIGIN)["added"] == 1


def _request(*, authenticated=None, origin=ORIGIN, scheme="https", host="roletrail.example",
             client="192.0.2.1"):
    headers = [(b"host", host.encode())]
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    return Request({"type": "http", "method": "GET", "path": "/resume", "query_string": b"",
                    "scheme": scheme, "headers": headers, "server": (host, 443),
                    "client": (client, 50000), "state": {"owner_authenticated": authenticated}})


@pytest.mark.parametrize("value", [None, False, 1, "true"])
def test_hosted_access_requires_trusted_exact_boolean(durable, value):
    with pytest.raises(HTTPException) as denied:
        require_owner(_request(authenticated=value))
    assert denied.value.status_code == 403


def test_owner_access_still_enforces_https_and_same_origin(durable):
    assert require_owner(_request(authenticated=True)) == ORIGIN
    assert require_owner(_request(authenticated=True, host="roletrail.example:443")) == ORIGIN
    for req in (_request(authenticated=True, scheme="http"),
                _request(authenticated=True, origin="https://foreign.example")):
        with pytest.raises(HTTPException):
            require_owner(req)
    duplicate = _request(authenticated=True)
    duplicate.scope["headers"].append((b"origin", ORIGIN.encode()))
    with pytest.raises(HTTPException):
        require_owner(duplicate)


def test_resume_studio_dependency_accepts_verified_hosted_owner_only(durable):
    isolated_app = FastAPI()
    isolated_app.include_router(resume_workspace.router)
    authorized = [False]

    @isolated_app.middleware("http")
    async def verified_boundary(request, call_next):
        request.state.owner_authenticated = authorized[0]
        return await call_next(request)

    with TestClient(isolated_app, base_url=ORIGIN) as client:
        assert client.get("/api/resume/master").status_code == 403
        authorized[0] = True
        response = client.get("/api/resume/master")
        assert response.status_code == 404
        assert "no saved master" in response.json()["detail"]
        assert client.get("/resume").status_code == 200


def test_local_owner_boundary_unchanged(monkeypatch):
    monkeypatch.delenv("JF_HOSTED", raising=False)
    assert require_owner(_request(host="localhost", client="127.0.0.1", scheme="http", origin=None)) == "http://localhost"
    with pytest.raises(HTTPException):
        require_owner(_request(host="localhost", client="192.0.2.1", scheme="http", origin=None))
