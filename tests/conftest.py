import socket
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest

# Aliased: pytest requires the pytest_configure hook parameter to be named
# exactly "config", which would otherwise shadow this import. The owner's .env is
# read once at import. Skip it, or real accounts and dates would steer the suite.
with patch("dotenv.dotenv_values", return_value={}), patch("dotenv.load_dotenv"):
    from jobfinder import config as jf_config, connector_vault, profile as jf_profile


# A frozen synthetic master résumé for parser and pipeline regression tests. The
# suite asserts exact section byte-counts, exact bullet strings and \section*
# commands against it; coupling those to a private master meant
# that editing the personal resume (changing its format or content) turned the
# whole suite red for reasons unrelated to the code under test. The guards and
# pipeline are exercised against real resume markup either way — this one just
# does not move when the user's does.
FIXTURE_MASTER = ROOT / "tests" / "fixtures" / "master_resume.tex"


@pytest.fixture(scope="session")
def master_tex() -> str:
    """A representative master resume (frozen fixture), so the guards are tested
    against real markup that does not change when the user edits their own."""
    return FIXTURE_MASTER.read_text(encoding="utf-8")


@pytest.fixture
def offline_x_search(monkeypatch):
    """Exercise the dormant adapter only with synthetic data and a stubbed transport."""
    monkeypatch.setattr(jf_config, "X_SEARCH_ENABLED", True)


@pytest.fixture(autouse=True)
def _isolate_connector_accounts(tmp_path, monkeypatch):
    """Regression tests must never read or replace a real user's saved accounts."""
    monkeypatch.setattr(connector_vault, "directory", lambda: tmp_path / "connector-accounts")


@pytest.fixture(autouse=True)
def _ignore_owner_search_settings(monkeypatch):
    """Saved preferences in this checkout belong to its owner. Tests supply their own.

    A test that points config.ROOT at a temporary folder still reads the files
    it writes there.
    """
    owner_files = {ROOT / "private" / "search-profile.json", ROOT / "jobfinder.yml"}
    for name in ("read_search_preferences", "_load_yaml"):
        original = getattr(jf_profile, name)

        def read(path, original=original):
            hosted_preferences = original.__name__ == "read_search_preferences" and jf_config.hosted()
            return {} if path in owner_files and not hosted_preferences else original(path)

        monkeypatch.setattr(jf_profile, name, read)


@pytest.fixture(autouse=True)
def _pin_default_master(monkeypatch):
    """Point the pipeline's default-master path at the frozen fixture.

    Tests that run tailor.run / the CLI / the web app read
    config.DEFAULT_MASTER_TEX, so without this they would load the user's live
    resume and inherit the same coupling the fixture above removes. MASTER_DIR
    is deliberately left alone so the suite exercises a clean checkout.
    """
    monkeypatch.setattr(jf_config, "DEFAULT_MASTER_TEX", str(FIXTURE_MASTER))
    monkeypatch.setattr(jf_config, "DEFAULT_AUTHOR", "Morgan Example")


@pytest.fixture
def unconfigured_discovery(monkeypatch, tmp_path):
    """Keep source orchestration real and isolate any adapters under test."""
    from jobfinder.discover import (
        adzuna, board_registry, careerjet, goldman, internal_boards, oracle_hcm,
        unstop, workday,
    )

    for setting in ("GREENHOUSE_BOARDS", "LEVER_BOARDS", "ASHBY_BOARDS", "RSS_FEEDS"):
        monkeypatch.setattr(jf_config, setting, [])
    monkeypatch.setattr(board_registry, "load", lambda: {})
    monkeypatch.setattr(jf_config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(adzuna, "configured", lambda: False)
    monkeypatch.setattr(careerjet, "configured", lambda: False)
    for source in (workday, oracle_hcm, goldman):
        monkeypatch.setattr(source, "SEEDS", [])

    def empty_board(*args, **kwargs):
        return []

    for board in ("amazon", "apple", "amd", "atlassian"):
        monkeypatch.setattr(internal_boards, board, empty_board)
    monkeypatch.setattr(unstop, "search", empty_board)


_LOOPBACK = {"127.0.0.1", "::1", "localhost", "", "0.0.0.0"}


def _is_loopback(address) -> bool:
    """Loopback and AF_UNIX are local IPC, not the network.

    asyncio builds a self-pipe with a 127.0.0.1 socketpair on Windows, and
    FastAPI's TestClient runs the ASGI app through a thread portal that needs
    it. Blocking those would make the web tests impossible to write while
    catching nothing real.
    """
    if not isinstance(address, tuple) or not address:
        return True  # AF_UNIX path or an unrecognised shape
    host = address[0]
    return isinstance(host, str) and host in _LOOPBACK


@pytest.fixture(autouse=True)
def no_network(monkeypatch, request):
    """Fail loudly on any outbound connection.

    Without this, a stub that silently fails to apply lets the suite hit the
    real internet: a mispatched board adapter once made a live request to
    boards-api.greenhouse.io and took 60 seconds to fail. "No network" should
    be enforced, not hoped for.

    Mark a test with @pytest.mark.network to opt out.
    """
    if request.node.get_closest_marker("network"):
        return

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create = socket.create_connection

    def guard(name, real, address_index):
        def wrapper(*args, **kwargs):
            address = args[address_index] if len(args) > address_index else None
            if _is_loopback(address):
                return real(*args, **kwargs)
            raise AssertionError(
                f"This test attempted a real network connection via {name} to "
                f"{address!r}. Stub the fetch layer, or mark the test with "
                f"@pytest.mark.network."
            )
        return wrapper

    monkeypatch.setattr(socket.socket, "connect",
                        guard("socket.connect", real_connect, 1))
    monkeypatch.setattr(socket.socket, "connect_ex",
                        guard("socket.connect_ex", real_connect_ex, 1))
    monkeypatch.setattr(socket, "create_connection",
                        guard("create_connection", real_create, 0))


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "network: test is allowed to make real network calls")
