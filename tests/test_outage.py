"""The outside warning depends on silence, so a signal must mean that checks work."""
from contextlib import closing
import threading
import time

import pytest

from jobfinder import monitor, monitor_state as state, outage, watch

SRC = monitor.Source("greenhouse:hackerrank", "HackerRank", 60)
OTHER = monitor.Source("greenhouse:groww", "Groww", 900)
URL = "https://check.example/private-value?x=1"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.db")
    monkeypatch.setenv(outage.KEY, URL)
    with closing(state.connect()) as conn:
        state.start(conn, monitor.Settings((SRC, OTHER), "preview", False), int(time.time()))
        yield conn


class Seen(list):
    connection = None


@pytest.fixture
def requests(monkeypatch):
    seen = Seen()

    class Connection:
        status, error = 200, None

        def __init__(self, host, port, timeout):
            self.host = host

        def request(self, method, path, body=None, headers=None):
            if self.error:
                raise self.error
            seen.append((method, self.host, path, body, headers))

        def getresponse(self):
            return self

        def close(self):
            pass

    monkeypatch.setattr(outage, "HTTPSConnection", Connection)
    seen.connection = Connection
    return seen


def checked(db, board, ago):
    with db:
        db.execute("""INSERT INTO priority_boards VALUES(?,?,0) ON CONFLICT(board)
                      DO UPDATE SET last_ok=excluded.last_ok""", (board, int(time.time()) - ago))


def test_signal_needs_working_feeds_and_carries_no_data(db, requests):
    assert outage.tick() == "withheld"  # Nothing has succeeded yet.
    checked(db, SRC.board, 30)
    assert outage.tick() == "sent"  # One broken board is not an outage.
    assert requests == [("GET", "check.example", "/private-value?x=1", None, {"User-Agent": "RoleTrail"})]
    checked(db, SRC.board, 7200)
    assert outage.tick() == "withheld" and len(requests) == 1


@pytest.mark.parametrize("status,error", [(302, None), (404, None), (500, None),
                                          (200, TimeoutError("private-value")), (200, OSError("private-value"))])
def test_failures_never_reveal_the_address(db, requests, capsys, status, error):
    checked(db, SRC.board, 30)
    requests.connection.status, requests.connection.error = status, error
    monitor.service_tick("outage", threading.Event())
    assert monitor.main(["test-outage"]) == 1
    output = capsys.readouterr().out
    assert "failed" in output and "private-value" not in output and "check.example" not in output


@pytest.mark.parametrize("url", ["http://check.example/x", "https://user:pass@check.example/x",
                                 "check.example", "https://check.example/a b"])
def test_invalid_address_stops_the_monitor_before_it_starts(tmp_path, monkeypatch, url):
    monkeypatch.setenv(outage.KEY, url)
    with pytest.raises(ValueError, match="https") as error:
        monitor.load_settings(tmp_path, preview=True)
    assert url not in str(error.value)


def test_off_by_default(tmp_path, monkeypatch, requests):
    monkeypatch.delenv(outage.KEY, raising=False)
    assert not monitor.load_settings(tmp_path, preview=True).outage
    assert outage.tick() == "off" and monitor.main(["test-outage"]) == 1 and not requests


def test_running_monitor_signals_in_preview(db, requests, monkeypatch):
    checked(db, SRC.board, 30)
    monkeypatch.setattr(monitor, "_fetch", lambda source, raw: {})
    stop = threading.Event()
    timer = threading.Timer(3, stop.set)
    timer.start()
    settings = monitor.Settings((SRC,), "preview", False, outage=True)
    assert monitor.run(settings, stop=stop) == 0
    timer.join()
    assert len(requests) == 1
    assert monitor.run(settings, once=True) == 0 and len(requests) == 1
