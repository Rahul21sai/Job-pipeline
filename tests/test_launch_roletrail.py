"""Exercise the desktop entry point without installing packages or launching a real browser."""

from __future__ import annotations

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
    monkeypatch.setattr(desktop, "open_window", lambda _: pytest.fail("unexpected window"))
    monkeypatch.setattr(desktop, "serve", lambda *_: pytest.fail("unexpected server"))
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        monkeypatch.setattr(desktop, "PORT", other.getsockname()[1])
        assert desktop.main([]) == 1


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
        assert live["socket"].getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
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
