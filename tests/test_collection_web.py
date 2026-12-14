from fastapi.testclient import TestClient

from jobfinder import collection, config
from jobfinder.web import app


def test_local_schedule_setup_and_protected_status(tmp_path, monkeypatch):
    path = tmp_path / "isolated.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    origin = "http://127.0.0.1:8765"
    with TestClient(
        app,
        client=("127.0.0.1", 50123),
        base_url=origin,
        headers={"Origin": origin, "X-RoleTrail": "local"},
    ) as client:
        assert client.get("/api/collection").json() == collection.status(path)
        assert not path.exists()
        payload = {"enabled": True, "interval_minutes": 45, "value": "backend"}
        endpoint = "/api/collection/instagram"
        for headers in (
            {"Origin": "null"},
            {"X-RoleTrail": "missing"},
            {"Origin": "https://example.org"},
        ):
            assert client.post(endpoint, headers=headers, json=payload).status_code == 403
        assert client.post(endpoint, json={**payload, "interval_minutes": 1}).status_code == 422
        response = client.post(endpoint, json=payload)
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        assert next(s for s in response.json()["schedules"] if s["source"] == "instagram")["enabled"]
        assert client.post(endpoint, json={**payload, "enabled": False}).status_code == 200
    monkeypatch.setenv("JF_ALLOWED_ORIGINS", "https://private.example")
    with TestClient(app, base_url="https://private.example") as remote:
        assert remote.get("/api/collection").status_code == 403

    with TestClient(app, base_url=origin, client=("192.0.2.1", 50000)) as remote_peer:
        assert remote_peer.get("/api/collection").status_code == 403
        assert (
            remote_peer.post(
                endpoint, json=payload, headers={"Origin": origin, "X-RoleTrail": "local"}
            ).status_code
            == 403
        )
