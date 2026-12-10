"""Start the existing local RoleTrail application in a Windows app window."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
PYTHON = VENV / "Scripts" / "python.exe"
HOST = "127.0.0.1"
PORT = 8765


def dependencies_ready() -> bool:
    # packaging is installed with pytest, one of the declared dependencies.
    from importlib.metadata import PackageNotFoundError, version

    try:
        from packaging.requirements import Requirement
    except ImportError:
        return False
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        requirement = Requirement(line)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        try:
            if version(requirement.name) not in requirement.specifier:
                return False
        except PackageNotFoundError:
            return False
    return True


def install() -> bool:
    print("RoleTrail needs a local Python environment and the packages in requirements.txt.")
    print("Setup downloads dependencies into this folder's .venv. No paid keys are needed.")
    if input("Install dependencies now? [y/N] ").strip().lower() not in {"y", "yes"}:
        print("Setup cancelled.")
        return False
    if not PYTHON.is_file():
        subprocess.run([sys.executable, "-I", "-m", "venv", str(VENV)], cwd=ROOT, check=True)
    subprocess.run(
        [str(PYTHON), "-I", "-m", "pip", "--require-virtualenv", "--disable-pip-version-check",
         "install", "-r", "requirements.txt"],
        cwd=ROOT, check=True,
    )
    return True


def open_window(url: str) -> None:
    for executable in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
        for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(variable)
            if not base or not Path(base).is_absolute():
                continue
            path = Path(base) / executable
            if path.is_file():
                try:
                    subprocess.Popen([str(path), "--app=" + url])
                    return
                except OSError:
                    continue
    try:
        os.startfile(url)
    except (OSError, AttributeError):
        print(f"Open {url} in your browser.")


def serve(listener: socket.socket) -> None:
    import uvicorn

    from jobfinder.web import app

    host, port = listener.getsockname()

    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started and not self.should_exit:
                url = f"http://{host}:{port}/"
                print(f"RoleTrail is running at {url}")
                print("Keep this window open. Press Ctrl+C here to stop RoleTrail.")
                open_window(url)

    config = uvicorn.Config(app, host=host, port=port, workers=1, proxy_headers=False,
                            log_level="warning", access_log=False)
    DesktopServer(config).run(sockets=[listener])


def main(args: list[str]) -> int:
    if sys.version_info < (3, 11):
        print("Install Python 3.13 for Windows, then start RoleTrail again.")
        return 1
    if args == ["--setup"]:
        return 0 if install() else 1
    if args or Path(sys.prefix).resolve() != VENV.resolve() or sys.prefix == sys.base_prefix:
        print("Open Start RoleTrail.cmd in your project folder.")
        return 1
    # Keep this exact socket through server startup. A second launch must never
    # open a browser on a port that may belong to a different service.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((HOST, PORT))
        except OSError:
            print(f"Cannot reserve {HOST}:{PORT}. Another copy or service may be running.")
            print("No window opened. Check the original console before trying again.")
            return 1
        if not dependencies_ready() and not install():
            return 1
        sys.path.insert(0, str(ROOT))
        serve(listener)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print("RoleTrail stopped.")
    except (OSError, EOFError, subprocess.CalledProcessError, ImportError):
        print("Could not start RoleTrail. Check Python, folder permissions and the installation.")
        sys.exit(1)
