"""Check the macOS service definition without loading it or touching the real account."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "install-monitor.sh"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX shell installer")


@pytest.fixture
def run(tmp_path):
    root = tmp_path / "Role & Trail"  # Spaces and XML characters in a folder name.
    (root / "tools").mkdir(parents=True)
    shutil.copy2(SCRIPT, root / "tools")
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "bin" / "python").symlink_to(sys.executable)
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "launchctl").write_text("#!/bin/sh\necho unexpected launchctl >&2\nexit 1\n")
    (fake / "launchctl").chmod(0o755)

    def call(*args, **env):
        return subprocess.run(
            ["bash", str(root / "tools" / SCRIPT.name), *args], capture_output=True, timeout=30,
            env={**os.environ, "HOME": str(tmp_path / "home"),
                 "PATH": f"{fake}:{os.environ['PATH']}", **env})
    return call, root.resolve(), tmp_path / "home"


def test_default_service_only_previews_and_restarts_after_a_crash(run):
    call, root, home = run
    result = call("print")
    assert result.returncode == 0, result.stderr
    job = plistlib.loads(result.stdout)
    assert job["ProgramArguments"] == [f"{root}/.venv/bin/python", "-m", "jobfinder.monitor",
                                       "run", "--preview"]
    assert job["WorkingDirectory"] == str(root)
    assert job["KeepAlive"] == {"SuccessfulExit": False} and job["ThrottleInterval"] == 60
    assert job["Umask"] == 0o077
    assert not {"TELEGRAM", "TOKEN", "SMTP"} & set("_".join(job["EnvironmentVariables"]).split("_"))
    assert not home.exists()


def test_live_mode_is_explicit_and_never_starts_optional_senders(run):
    job = plistlib.loads(run[0]("print", "--live").stdout)
    assert job["ProgramArguments"][-1] == "run"


@pytest.mark.parametrize("args", [(), ("start",), ("install", "--preview"), ("status", "--live"),
                                  ("print", "--live", "x")])
def test_unknown_arguments_change_nothing(run, args):
    call, _, home = run
    assert call(*args).returncode == 2
    assert not home.exists()


@pytest.mark.parametrize("loads", [True, False])
def test_install_succeeds_only_with_a_heartbeat(run, loads):
    """A loaded service can still hang, for example while macOS waits for consent."""
    call, root, home = run
    fake = home.parent / "fake"
    (fake / "uname").write_text("#!/bin/sh\necho Darwin\n")
    (fake / "plutil").write_text("#!/bin/sh\nexit 0\n")
    (fake / "launchctl").write_text(
        f'#!/bin/sh\nmark="{fake}/loaded"\ncase "$1" in\n'
        '  bootstrap) touch "$mark" ;;\n  bootout) rm -f "$mark" ;;\n  print) test -f "$mark" ;;\nesac\n')
    (root / ".venv/bin/python").unlink()
    (root / ".venv/bin/python").write_text(
        f'#!/bin/sh\ncase "$*" in\n  *health) exit {0 if loads else 1} ;;\n  *check*) exit 0 ;;\n'
        f'  *) exec "{sys.executable}" "$@" ;;\nesac\n')
    for tool in (*fake.iterdir(), root / ".venv/bin/python"):
        tool.chmod(0o755)
    result = call("install", ROLETRAIL_WAIT="1")
    plist = home / "Library/LaunchAgents/com.roletrail.monitor.plist"
    assert (result.returncode == 0) == loads, result.stderr
    assert plist.exists() == loads and (fake / "loaded").exists() == loads
    assert (b"confirmed its heartbeat" in result.stdout) == loads


def test_label_cannot_escape_the_agents_folder(run):
    assert run[0]("print", ROLETRAIL_LABEL="../x").returncode == 2
