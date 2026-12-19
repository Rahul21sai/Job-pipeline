"""Exercise the local session without touching a user's tasks, accounts or browser."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from jobfinder import collection, config, employer_jobs, web
from tools import local_session as session


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    private = tmp_path / "private"
    private.mkdir()
    monkeypatch.setattr(session, "PRIVATE", private)
    monkeypatch.setattr(session, "ROOT", tmp_path)
    monkeypatch.setattr(session, "ADDRESS", private / "dashboard-url.txt")
    monkeypatch.setattr(session, "HALT", private / "session.stop")
    return private


@pytest.mark.parametrize("action", ["dashboard", "monitor", "collector", "supervise"])
def test_hidden_worker_priority_is_explicit(workspace, monkeypatch, action):
    popen = Mock()
    monkeypatch.setattr(session.subprocess, "Popen", popen)
    monkeypatch.setattr(session.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(session.subprocess, "NORMAL_PRIORITY_CLASS", 0x20, raising=False)
    session.spawn(action)
    assert popen.call_args.kwargs["creationflags"] == (0x08000000 if action == "supervise" else 0x08000020)


def test_session_leases_are_independent_and_release_on_exit(workspace):
    assert not any(session.worker_status().values())
    with session.claim("supervisor") as acquired:
        assert acquired
        assert session.running("supervisor")
        assert session.supervise() == 0  # duplicate startup
        with session.claim("collector") as other:
            assert other and session.running("collector")
    assert not any(session.worker_status().values())


def test_recovery_preserves_live_workers_and_waits_before_retry(workspace, monkeypatch):
    calls = []

    def spawn(name):
        calls.append(name)
        return SimpleNamespace(pid=len(calls), poll=lambda: None)

    monkeypatch.setattr(session, "spawn", spawn)
    children, failures, retry, started = {}, {}, {}, {}

    def tick(now):
        session.reconcile(children, failures, retry, started, now)

    with session.claim("monitor"):
        tick(0)
        assert calls == ["dashboard", "collector"]
        children["dashboard"].poll = lambda: 1
        tick(1)
        tick(2)
        assert calls == ["dashboard", "collector"]
        tick(3)
        assert calls[-1] == "dashboard" and len(calls) == 3
    tick(4)
    assert calls == ["dashboard", "collector", "dashboard", "monitor"]
    session.HALT.touch()
    children["monitor"].poll = lambda: 1
    tick(50)
    tick(100)
    assert len(calls) == 4


def test_failed_start_retries_one_role_without_writing_private_errors(workspace, monkeypatch):
    def spawn(name):
        if name == "monitor":
            raise OSError("private details")
        return SimpleNamespace(pid=123, poll=lambda: None)

    monkeypatch.setattr(session, "spawn", spawn)
    retry = {}
    session.reconcile({}, {}, retry, {}, 2)
    assert retry == {"monitor": 17}
    assert "private details" not in (workspace / "supervisor.log").read_text()


@pytest.mark.parametrize("value", ["https://example.org/", "http://127.0.0.1:8765/other",
                                   "http://127.0.0.1:90000/", "http://user@127.0.0.1:80/"])
def test_only_open_a_loopback_dashboard(workspace, monkeypatch, value):
    session.ADDRESS.write_text(value)
    connection = Mock(side_effect=AssertionError("No connection expected"))
    monkeypatch.setattr(session, "HTTPConnection", connection)
    assert not session.ready_address()
    connection.assert_not_called()


def test_open_checks_port_and_health_before_handing_off(workspace, monkeypatch):
    url = "http://127.0.0.1:8765/"
    session.ADDRESS.write_text(url)
    connection = Mock()
    monkeypatch.setattr(session, "HTTPConnection", connection)
    conn = connection.return_value
    conn.request.side_effect = ConnectionRefusedError
    assert not session.ready_address()
    conn.request.side_effect = None
    reply = conn.getresponse.return_value
    reply.status = 200
    reply.read.side_effect = [b'{"status":"starting"}', b'{"status":"ready"}']
    assert not session.ready_address()
    monkeypatch.setattr(session, "running", lambda name: True)
    monkeypatch.setattr(session, "spawn", Mock(side_effect=AssertionError))
    monkeypatch.setattr(session.os, "startfile", Mock(), raising=False)
    monkeypatch.chdir(workspace)
    assert session.main("open") == 0
    session.os.startfile.assert_called_once_with(url)
    conn.request.assert_called_with("GET", "/api/health")


def test_worker_status_and_supervised_dashboard_do_not_start_another_collector(workspace, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", workspace / "example.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(employer_jobs, "prewarm", lambda: None)
    monkeypatch.setattr(collection, "start_worker", Mock(side_effect=AssertionError("duplicate")))
    monkeypatch.setattr(web.app.state, "local_workers", session.worker_status, raising=False)

    async def launch():
        async with web.lifespan(web.app):
            with session.claim("supervisor"):
                client = TestClient(web.app, base_url="http://localhost")
                status = client.get("/api/coverage").json()["workers"]
                assert status["supervisor"] and not status["collector"]

    asyncio.run(launch())


def test_stop_persists_until_the_next_explicit_start(workspace, monkeypatch):
    monkeypatch.chdir(workspace)
    assert session.main("stop") == 0
    assert session.HALT.is_file()
    assert all((workspace / f"{name}.stop").exists() for name in session.WORKERS)


def test_daily_worker_keeps_running_after_failed_tick(workspace, monkeypatch):
    from jobfinder import new_job_mail
    stopped = Mock()
    stopped.is_set.side_effect = [False, False, True]
    monkeypatch.setattr(new_job_mail, "tick", Mock(side_effect=[OSError("private"), "disabled"]))
    session._daily_alerts(stopped)
    assert new_job_mail.tick.call_count == 2
    assert stopped.wait.call_count == 2
    assert "private" not in (workspace / "supervisor.log").read_text()
