"""Keep the single-user dashboard and its saved files inside their workspace."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

import jf
from jobfinder import config, store
from jobfinder.web import app


LOCAL_URL = "http://127.0.0.1:8765"


@pytest.fixture(autouse=True)
def isolated_dashboard(monkeypatch, tmp_path):
    monkeypatch.delenv("JF_ALLOWED_ORIGINS", raising=False)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "dashboard.db")


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/status"),
    ("GET", "/api/profile"),
    ("GET", "/api/tracker/export.xlsx"),
    ("GET", "/api/pdf/1"),
    ("POST", "/api/outcome"),
])
def test_rejects_untrusted_host_before_workspace_access(monkeypatch, method, path):
    def should_not_read_data(*args, **kwargs):
        pytest.fail("An untrusted host reached the workspace")

    monkeypatch.setattr(store, "session", should_not_read_data)
    with TestClient(app, base_url=LOCAL_URL) as client:
        response = client.request(method, path, headers={
            "Host": "untrusted.example:8765",
            "Origin": "http://untrusted.example:8765",
            "Sec-Fetch-Site": "same-origin",
            "X-Forwarded-Host": "127.0.0.1:8765",
        })
    assert response.status_code == 400
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("headers", [
    {"Origin": "http://127.0.0.1:8766"},
    {"Origin": "null"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "same-site"},
    [("Origin", LOCAL_URL), ("Origin", "https://elsewhere.example")],
])
def test_rejects_cross_origin_reads_and_writes(headers):
    with TestClient(app, base_url=LOCAL_URL) as client:
        assert client.get("/api/tracker/export.csv", headers=headers).status_code == 403
        assert client.post("/api/outcome", headers=headers).status_code == 403


@pytest.mark.parametrize("base_url", [LOCAL_URL, "http://localhost:8765", "http://[::1]:8765"])
def test_local_api_supports_cli_reads_and_same_origin_browser_write(base_url):
    # Starlette's TestClient in some supported versions cannot split IPv6 URLs.
    authority = base_url.removeprefix("http://")
    with TestClient(app, base_url=LOCAL_URL, headers={"Host": authority}) as client:
        assert client.get("/api/status").status_code == 200
        response = client.post("/api/outcome", data={"application_id": 1, "outcome": "prepared"},
                               headers={"Origin": base_url, "Sec-Fetch-Site": "same-origin"})
    assert response.status_code == 200
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert response.headers["Referrer-Policy"] == "same-origin"


def test_requires_exact_https_origin_for_authenticated_proxy(monkeypatch):
    origin = "https://dashboard.example"
    with TestClient(app, base_url=origin) as client:
        assert client.get("/api/status").status_code == 400

    monkeypatch.setenv("JF_ALLOWED_ORIGINS", origin)
    with TestClient(app, base_url=origin) as client:
        assert client.get("/api/status", headers={"Host": "dashboard.example:443"}).status_code == 200
        assert client.get("/api/status", headers={"Origin": origin}).status_code == 200
        for host in ("dashboard.example:4430", "dashboard.example.evil.test", "other.example",
                     "dashboard.example@localhost", "localhost/path", "[::1"):
            assert client.get("/api/status", headers={"Host": host}).status_code == 400
        assert client.get("/api/status", headers=[("Host", "localhost"),
                                                 ("Host", "dashboard.example")]).status_code == 400
    with TestClient(app, base_url="http://dashboard.example") as client:
        assert client.get("/api/status").status_code == 400


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.0.2", "dashboard.example"])
def test_cli_refuses_nonloopback_bind(host, monkeypatch):
    def should_not_bind(*args, **kwargs):
        pytest.fail("A non-loopback listener was requested")

    monkeypatch.setattr(uvicorn, "run", should_not_bind)
    assert jf.main(["serve", "--host", host]) == 2


def test_cli_resolves_localhost_to_a_loopback_literal(monkeypatch):
    settings = {}
    monkeypatch.setattr(uvicorn, "run", lambda _app, **kwargs: settings.update(kwargs))
    assert jf.main(["serve", "--host", "localhost"]) == 0
    assert settings["host"] == "127.0.0.1"
    assert settings["forwarded_allow_ips"] == "127.0.0.1,::1"


_CHECKOUT_PROBE = """
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from jobfinder import config, store
from jobfinder.profile import load_profile
from jobfinder.web import app

owner, other = sys.argv[1:]
assert config.ROOT == Path.cwd()
assert config.DEFAULT_AUTHOR == owner + " environment"
assert config.env("ANTHROPIC_API_KEY") == "sk-ant-fixture-" + owner
profile = load_profile()
assert profile.author == owner + " profile"
assert "private-marker-" + owner in profile.master_tex
assert "private-marker-" + other not in profile.master_tex

generated = config.OUTPUT_DIR / (owner + ".pdf")
foreign = config.ROOT.parent / other / "output" / (other + ".pdf")
with store.session() as conn:
    ident = store.record_application(conn, company=owner, role="Developer", pdf_path=str(generated))
    outside = store.record_application(conn, company="Outside path", role="Developer", pdf_path=str(foreign))

with TestClient(app, base_url="http://127.0.0.1:8765") as client:
    form = client.get("/profile")
    assert form.status_code == 200 and form.headers["Referrer-Policy"] == "same-origin"
    saved = client.post("/profile", data={"target_titles": "Developer " + owner, "locations": "Remote"},
                        headers={"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"},
                        follow_redirects=False)
    assert saved.status_code == 303, saved.text
    assert load_profile().target_titles == ["Developer " + owner]
    status = client.get("/api/status")
    assert status.json()["applications"] == 2, status.text
    assert owner not in status.text and other not in status.text
    assert client.get(f"/api/pdf/{ident}").content == ("%PDF-" + owner).encode()
    assert client.get(f"/api/pdf/{outside}").status_code == 404
    applications = client.get("/api/applications").json()
    assert {row["id"]: row["pdf"] for row in applications} == {ident: True, outside: False}
    export = client.get("/api/tracker/export.csv")
    assert export.status_code == 200 and owner in export.text and other not in export.text
    assert str(config.ROOT) not in export.text
"""


def test_two_checkout_processes_keep_private_state_separate(tmp_path, master_tex):
    repo = Path(__file__).resolve().parents[1]
    owners = ("fixture-alpha-owner", "fixture-beta-owner")
    for owner in owners:
        checkout = tmp_path / owner
        shutil.copytree(repo / "jobfinder", checkout / "jobfinder",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (checkout / ".env").write_text(
            f"JF_AUTHOR={owner} environment\nANTHROPIC_API_KEY=sk-ant-fixture-{owner}\n",
            encoding="utf-8",
        )
        (checkout / "jobfinder.yml").write_text(
            f"author: {owner} profile\nmaster_tex: master/resume.tex\n", encoding="utf-8",
        )
        (checkout / "master").mkdir()
        (checkout / "master" / "resume.tex").write_text(
            f"% private-marker-{owner}\n{master_tex}", encoding="utf-8",
        )
        (checkout / "output").mkdir()
        (checkout / "output" / f"{owner}.pdf").write_bytes(f"%PDF-{owner}".encode())

    env = {key: value for key, value in os.environ.items()
           if key != "PYTHONPATH" and not key.startswith(("JF_", "ICA_"))}
    for owner, other in (owners, owners[::-1]):
        result = subprocess.run([sys.executable, "-c", _CHECKOUT_PROBE, owner, other],
                                cwd=tmp_path / owner, env=env, capture_output=True,
                                text=True, timeout=30)
        assert result.returncode == 0, result.stderr

    assert all((tmp_path / owner / "data" / "jobfinder.db").is_file() for owner in owners)
