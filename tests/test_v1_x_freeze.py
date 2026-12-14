"""V1 accepts public X links, but never accesses an X account or spends its quota."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

from jobfinder import collection, config, connector_vault, inbox, inbox_sources, intake_web
from jobfinder import provider_setup_service as setup
from jobfinder.web import app

ORIGIN = "http://127.0.0.1:8765"
TOKEN = "fictional-token-for-a-previous-installation"


@pytest.fixture
def client(tmp_path, monkeypatch):
    assert not config.X_SEARCH_ENABLED
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "local.db")
    monkeypatch.setattr(intake_web, "_pending", intake_web.OrderedDict())
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", TOKEN)
    monkeypatch.setattr(inbox_sources, "request", lambda *a, **kw: pytest.fail("Unexpected provider request"))
    # Test the scheduler explicitly below, without starting a background thread.
    return TestClient(app, client=("127.0.0.1", 50501), base_url=ORIGIN,
                      headers={"Origin": ORIGIN, "X-RoleTrail": "local"})


def test_restored_credentials_can_only_be_removed(client):
    values = {"JOBFINDER_X_BEARER_TOKEN": TOKEN}
    connector_vault.replace("x", values)
    assert setup.auth_snapshot("x") == {}
    with pytest.raises(setup.Invalid, match="V2"):
        setup.probe("x", values)
    path = "/api/connector-setup"
    entities = client.get(path)
    assert TOKEN not in entities.text
    state = next(row for row in entities.json()["connectors"] if row["id"] == "x")
    assert state["verification"] == "disabled" and state["managed"]
    assert not state["configured"] and not state["fields"] and not state["verify_supported"]
    for action, data, code in (("save", {"fields": {"token": "new-token"}}, 422), ("verify", {}, 409)):
        result = client.post(f"{path}/x/{action}", json=data)
        assert result.status_code == code and "V2" in result.text
    assert connector_vault.account("x") == values
    assert not client.post(path + "/x/clear", json={}).json()["managed"]
    assert not connector_vault.account("x")


def test_live_preview_and_cli_disabled_but_manual_links_work(client, monkeypatch, capsys):
    with pytest.raises(inbox_sources.InboxProblem, match="V2"):
        inbox_sources.x_signals(inbox_sources.request, "hiring", 10)
    assert inbox.main(["x", "--query", "hiring"]) == 1
    output = capsys.readouterr()
    assert "V2" in output.out + output.err
    monkeypatch.setattr(inbox_sources, "x_signals", lambda *a: pytest.fail("X adapter invoked"))
    assert client.get("/api/sources/overview").json()["intake"]["x"]["state"] == "disabled"
    path = "/api/intake/preview"
    search = client.post(path, json={"source": "x", "value": "hiring", "live": True})
    assert search.status_code == 403 and "V2" in search.text
    local = client.post(path, json={"source": "links", "value": "https://x.com/team/status/56789?ref=private"})
    assert local.json()["items"] == [{"kind": "social", "platform": "X", "url": "https://x.com/i/web/status/56789"}]


@pytest.mark.parametrize("interrupted", (False, True))
def test_legacy_schedule_ignored_even_on_explicit_replay(client, monkeypatch, interrupted):
    with monkeypatch.context() as previous:
        previous.setattr(config, "X_SEARCH_ENABLED", True)
        collection.configure("x", True, value="saved search", now=100)
    if interrupted:
        with sqlite3.connect(config.DB_PATH) as db:
            db.execute("UPDATE collection_schedules SET active_run=1 WHERE source='x'")
    collection.configure("telegram", True, now=100)
    result = client.post("/api/collection/x", json={"enabled": True, "interval_minutes": 45, "value": "hiring"})
    assert result.status_code == 422 and "V2" in result.text
    assert "x" not in collection.available_sources()
    with pytest.raises(ValueError, match="V2"):
        collection.collect("x", "hiring", "")
    schedules = client.get("/api/collection").json()["schedules"]
    x = next(s for s in schedules if s["source"] == "x")
    assert not x["running"] and not x["enabled"] and not x["value"] and "V2" in x["disabled_reason"]

    def collect(source, *args):
        assert source == "telegram"
        return collection.Batch()

    assert collection.run_due(clock=lambda: 120, collector=collect, sources=("x",)) == {}
    assert collection.run_due(clock=lambda: 120, collector=collect) == {"telegram": "ok"}
    assert [run["source"] for run in collection.status()["runs"]] == ["telegram"]
    assert client.post("/api/collection/x", json={"enabled": False, "interval_minutes": 45}).status_code == 200
