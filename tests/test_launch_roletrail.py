"""Exercise the desktop entry point without installing packages or launching a real browser."""

from __future__ import annotations

import errno
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
import uvicorn

from tools import launch_roletrail as desktop


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    root = tmp_path / "RoleTrail demo & pilot"
    root.mkdir()
    venv = root / ".venv"
    monkeypatch.setattr(desktop, "ROOT", root)
    monkeypatch.setattr(desktop, "VENV", venv)
    monkeypatch.setattr(desktop, "PYTHON", venv / "Scripts" / "python.exe")
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setattr(sys, "path", list(sys.path))
    return root


def test_install_only_after_opt_in(checkout, monkeypatch):
    commands = []
    monkeypatch.setattr(subprocess, "run", lambda command, **opts: commands.append((command, opts)))
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert desktop.main(["--setup"]) == 1
    assert not commands
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert desktop.main(["--setup"]) == 0
    create, install = commands
    assert create[0] == [sys.executable, "-I", "-m", "venv", str(checkout / ".venv")]
    assert install[0][0] == str(checkout / ".venv" / "Scripts" / "python.exe")
    assert install[0][-3:] == ["install", "-r", "requirements.txt"]
    assert "--require-virtualenv" in install[0]
    assert all(options == {"cwd": checkout, "check": True} for _, options in commands)


def test_declared_versions_and_platform_markers(checkout):
    req = checkout / "requirements.txt"
    req.write_text("pytest>=6\nabsent-package; sys_platform == 'test-platform'\n")
    assert desktop.dependencies_ready()
    req.write_text("pytest>=1000\n")
    assert not desktop.dependencies_ready()
    req.write_text("absent-roletrail-package\n")
    assert not desktop.dependencies_ready()


def test_external_bind_and_wrong_interpreter_are_rejected(checkout, monkeypatch):
    monkeypatch.setattr(desktop, "serve", lambda *_: pytest.fail("unexpected server"))
    assert desktop.main(["--host", "0.0.0.0"]) == 1
    monkeypatch.setattr(sys, "prefix", sys.base_prefix)
    assert desktop.main([]) == 1


def test_busy_port_never_opens_existing_service(checkout, monkeypatch):
    opened = []
    served = []
    monkeypatch.setattr(desktop, "open_window", opened.append)
    monkeypatch.setattr(desktop, "dependencies_ready", lambda: True)
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        monkeypatch.setattr(desktop, "PORT", other.getsockname()[1])
        monkeypatch.setattr(desktop, "serve", lambda sock: served.append(sock.getsockname()))
        assert desktop.main([]) == 0
        assert len(served) == 1 and served[0][0] == "127.0.0.1"
        assert served[0][1] != other.getsockname()[1]
        other.setblocking(False)
        with pytest.raises(BlockingIOError):
            other.accept()
    assert not opened


def test_repeated_launch_does_not_duplicate_service(checkout, monkeypatch):
    monkeypatch.setattr(desktop, "PORT", 0)
    monkeypatch.setattr(desktop, "dependencies_ready", lambda: True)
    starts = []

    def serve(listener):
        starts.append(listener.getsockname())
        assert desktop.main([]) == 1

    monkeypatch.setattr(desktop, "serve", serve)
    assert desktop.main([]) == desktop.main([]) == 0
    assert len(starts) == 2


def test_reserved_windows_ports_fall_back_to_os_allocation(monkeypatch):
    calls = []
    closed = []

    class Listener:
        def setsockopt(self, *args):
            pass

        def bind(self, addr):
            calls.append(addr)
            if addr[1]:
                raise PermissionError(errno.EACCES, "Reserved")

        def close(self):
            closed.append(True)

    monkeypatch.setattr(socket, "socket", lambda *a: Listener())
    sock = desktop.reserve_listener()
    assert calls == [("127.0.0.1", p) for p in (8765, 8766, 0)]
    assert len(closed) == 2
    sock.close()


def test_local_servers_denied_show_error_without_opening(checkout, monkeypatch, capsys):
    def refused():
        raise PermissionError(errno.EACCES, "Local server denied")

    monkeypatch.setattr(desktop, "reserve_listener", refused)
    monkeypatch.setattr(desktop, "serve", lambda *_: pytest.fail("unexpected server"))
    assert desktop.main([]) == 1
    assert "Local server denied" in capsys.readouterr().out


def test_ready_app_opens_only_after_listening_and_releases_port(checkout, monkeypatch):
    from jobfinder.web import app

    monkeypatch.setattr(desktop, "PORT", 0)
    monkeypatch.setattr(desktop, "dependencies_ready", lambda: True)
    monkeypatch.setattr(desktop, "install", lambda: pytest.fail("unexpected installation"))
    opened = []
    live = {}
    original_startup = uvicorn.Server.startup

    async def inspect(server, sockets):
        assert not opened
        assert server.config.app is app
        assert not server.config.proxy_headers
        assert len(sockets) == 1
        live["socket"] = sockets[0]
        await original_startup(server, sockets=sockets)

    def open_window(url):
        host, port = live["socket"].getsockname()
        assert host == "127.0.0.1"
        # Connecting proves the port is listening on every platform. macOS cannot
        # read SO_ACCEPTCONN.
        socket.create_connection((host, port), timeout=5).close()
        assert url == f"http://127.0.0.1:{port}/"
        opened.append(url)

    async def stop_after_startup(server):
        server.should_exit = True

    monkeypatch.setattr(uvicorn.Server, "startup", inspect)
    monkeypatch.setattr(uvicorn.Server, "main_loop", stop_after_startup)
    monkeypatch.setattr(desktop, "open_window", open_window)
    assert desktop.main([]) == 0
    assert len(opened) == 1
    assert live["socket"].fileno() == -1


def test_browser_app_mode_and_default_browser_fallback(checkout, monkeypatch):
    monkeypatch.delenv("ROLETRAIL_BROWSER_TAB", raising=False)
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(checkout))
    chrome = checkout / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.touch()
    commands = []
    monkeypatch.setattr(subprocess, "Popen", commands.append)
    monkeypatch.setattr(os, "startfile", commands.append, raising=False)
    url = "http://127.0.0.1:8765/"
    desktop.open_window(url)
    assert commands == [[str(chrome), "--app=" + url]]
    chrome.unlink()
    desktop.open_window(url)
    assert commands[-1] == url


def test_browser_tab_uses_windows_default_browser(monkeypatch, capsys):
    url = "http://127.0.0.1:8765/"
    opened = []
    monkeypatch.setenv("ROLETRAIL_BROWSER_TAB", "1")
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda *args: pytest.fail("app window"))
    desktop.open_window(url)
    assert opened == [url]
    monkeypatch.delattr(os, "startfile")
    desktop.open_window(url)
    assert url in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != "win32", reason="runs a Windows batch file")
def test_cmd_runs_existing_environment_from_another_folder(checkout):
    # A minimal virtual environment with no modules. Refuse repair at the
    # prompt so this test can never download packages or open the UI.
    import shutil

    command = "Start RoleTrail.cmd"
    source = Path(__file__).resolve().parents[1]
    shutil.copyfile(source / command, checkout / command)
    (checkout / "tools").mkdir()
    shutil.copyfile(source / "tools" / "launch_roletrail.py", checkout / "tools" / "launch_roletrail.py")
    subprocess.run([sys.executable, "-I", "-m", "venv", "--without-pip", str(desktop.VENV)],
                   check=True, timeout=45)
    wrapper = checkout.parent / "start-test.cmd"
    wrapper.write_text('@call "RoleTrail demo & pilot\\Start RoleTrail.cmd"\n', encoding="ascii")
    result = subprocess.run(
        ["cmd.exe", "/d", "/c", wrapper.name],
        cwd=checkout.parent, input="n\n\n", text=True, capture_output=True, timeout=20,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Setup cancelled." in result.stdout
