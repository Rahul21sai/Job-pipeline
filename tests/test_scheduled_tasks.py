"""Exercise Windows task installers against a fake scheduler."""

from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="uses Windows PowerShell and account identity")
def test_scheduled_tasks_are_isolated_and_legacy_migration_is_explicit(tmp_path):
    result = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(Path(__file__).with_name("scheduled_task_fixtures.ps1")),
            "-Sandbox", str(tmp_path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
