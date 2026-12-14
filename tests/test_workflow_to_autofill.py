"""Follow a synthetic job from the local agent into the packaged browser helper."""

import io
import json
import shutil
import subprocess
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, store
from jobfinder.discover.base import JobPosting
from jobfinder.web import app


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "owner.sqlite3")
    ident = "cef22e01-1274-4d3c-acd2-32f7b807c143"
    url = "https://jobs.ashbyhq.com/oak/" + ident
    job = JobPosting("ashby:oak", "Oak Example", "Backend Engineer", "Bengaluru",
                     url, description="Build SQL services in Python.", board_posting_id=ident)
    with store.session() as conn:
        store.upsert_job(conn, job)
    origin = "http://127.0.0.1:8765"
    client = TestClient(app, base_url=origin, client=("127.0.0.1", 50192),
                        headers={"Origin": origin, "X-RoleTrail": "local"})
    return client, job


def send(client, path, payload):
    response = client.post(path, json=payload)
    response.raise_for_status()
    return response.json()


def test_agent_observes_preparation_and_only_actual_submission(pilot):
    client, job = pilot
    key = job.fingerprint
    action = "/api/agent/command"
    proposal = send(client, action, {"text": "work on this job", "job": key})
    assert proposal["result"]["confirm_command"] == "start" and not proposal["vacancy"]["saved"]
    started = send(client, action, {"command": "start", "job": key, "confirmed": True})
    assert started["vacancy"]["saved"] and started["vacancy"]["run"]
    contact = {"first": "Morgan", "last": "Example", "email": "morgan@example.test",
               "city": "Bengaluru", "portfolio": "https://morgan.example.test"}
    send(client, "/api/autofill/profile", {"values": contact})
    version = send(client, "/api/resume/versions",
                   {"job": key, "master": "Morgan Example\n- Built a Python service.",
                    "jd": job.description})
    approved = send(client, f"/api/resume/versions/{version['id']}/approve", {"reviewed": True})
    assert approved["approved_at"]
    response = send(client, action, {"command": "autofill", "job": key})
    assert response["result"]["href"].startswith("/autofill?job=")
    assert client.get(response["result"]["href"]).status_code == 200
    packet = send(client, "/api/autofill/packet", {"job": key})
    assert packet["target"] == job.url + "/application"
    assert packet["values"]["email"] == contact["email"]
    state = client.get("/api/agent/state", params={"job": key}).json()
    assert state["vacancy"]["packet_prepared_at"] and not state["vacancy"]["applied"]
    assert contact["email"] not in json.dumps(state)
    tracker_headers = {"X-RoleTrail": "tracker"}
    tracked = client.post("/api/tracker/from-catalog", data={"catalog_key": key}, headers=tracker_headers)
    tracked.raise_for_status()
    ident = tracked.json()["id"]
    assert not client.get("/api/agent/state", params={"job": key}).json()["vacancy"]["applied"]
    sent = client.post(f"/api/tracker/{ident}/sent", headers=tracker_headers, data={
        "at": "2026-01-02T10:00:00Z", "channel": "careers_page", "source": "none",
    })
    sent.raise_for_status()
    final = client.get("/api/agent/state", params={"job": key}).json()["vacancy"]
    assert final["applied"] and final["tracker_id"] == ident


def test_downloaded_extension_consumes_actual_server_packet(pilot, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required to execute the packaged browser validator.")
    client, job = pilot
    send(client, "/api/autofill/profile", {"values": {"email": "candidate@example.test", "city": "Bengaluru"}})
    packet = send(client, "/api/autofill/packet", {"job": job.fingerprint})
    response = client.get("/autofill/extension.zip")
    response.raise_for_status()
    assert response.headers["content-type"] == "application/zip"
    with ZipFile(io.BytesIO(response.content)) as bundle:
        names = set(bundle.namelist())
        assert names == {"manifest.json", "popup.html", "popup.css", "popup.mjs", "assist.mjs", "packet.mjs", "portal.mjs"}
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["action"]["default_popup"] in names
        assert not manifest.get("host_permissions")
        assert all(b"candidate@example.test" not in bundle.read(name) for name in names)
        bundle.extractall(tmp_path)
    script = """
        import {readFileSync} from 'node:fs';
        import {validatePacket, localJob} from './packet.mjs';
        const packet = JSON.parse(readFileSync(0, 'utf8'));
        const local = 'http://127.0.0.1:8765/autofill?' + new URLSearchParams({job:packet.job.id});
        const valid = validatePacket(packet, localJob(local));
        if (valid?.values.email !== 'candidate@example.test' || valid.target !== packet.target ||
            validatePacket(packet, 'another-job') ||
            validatePacket(packet, packet.job.id, packet.expires_at)) process.exit(1);
    """
    result = subprocess.run([node, "--input-type=module", "-e", script], cwd=tmp_path,
                            input=json.dumps(packet), text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
