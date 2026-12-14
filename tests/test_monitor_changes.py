"""Exercise durable diffs, opt-in workers and board controls without real accounts."""

from contextlib import closing
import json
from threading import Event, Timer
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
import pytest

from jobfinder import approvals, collection, config, monitor, monitor_changes, monitor_delivery
from jobfinder import monitor_state as state, watch
from jobfinder.web import app
from tests.test_home_dashboard import chromium as chromium
from tests.test_monitor import SRC, posting, sample, deliver

T = 1760000000
LOCAL = "http://127.0.0.1:8765"
URL = "/api/monitor/settings"
HEADERS = {"origin": LOCAL, "x-roletrail": "local"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.db")
    monkeypatch.setattr(monitor, "telegram_ready", lambda: False)
    monkeypatch.setattr(monitor_delivery, "deliver", lambda _: pytest.fail("unexpected delivery"))
    monkeypatch.delenv("JF_HOSTED", raising=False)


@pytest.fixture
def db():
    with closing(state.connect()) as db:
        state.start(db, monitor.Settings((SRC,), "telegram", True, change_alerts=True), T)
        yield db


@pytest.fixture
def browser_client():
    return TestClient(app, base_url=LOCAL, client=("127.0.0.1", 50100))


def observe(seconds, *jobs, scope="profile", notify=True):
    return monitor.poll(SRC, True, fetch=sample(*jobs), clock=lambda: T+seconds,
                        scope=scope, notify=notify)


def test_local_history_ignores_cosmetic_edits_failures_and_single_missing_polls(db):
    original = posting(1, T)
    observe(0, original)
    observe(60, dict(original, title="  Software   Engineer I ",
                     absolute_url=original["absolute_url"]+"?utm_source=x"))
    assert not monitor.status_report()["changes"]
    observe(120)
    observe(180, original)
    assert not monitor.status_report()["changes"]
    observe(240)
    assert observe(300, dict(original, title=None)).failed
    assert not monitor.status_report()["changes"]
    observe(360)
    observe(420)
    [event] = monitor.status_report()["changes"]
    assert event["kind"] == "no longer listed" and event["status"] == "local"
    assert event["detected"] == T+360 and deliver(db,T+420) is None
    observe(480, original)
    observe(540, dict(original, content="Changed role text", location={"name": "Bangalore"}))
    edit, relist, _ = monitor.status_report()["changes"]
    assert set(edit["detail"]) == {"description", "location"}
    assert edit["detail"]["location"] == ["Bengaluru, India", "Bangalore"]
    assert relist["kind"] == "relisted"
    observe(600, dict(original, application_deadline=watch._stamp(T+590)))
    assert monitor.status_report()["changes"][0]["kind"] == "deadline passed"
    observe(2*watch.DAY, original)
    assert len(monitor.status_report()["changes"]) == 4


def test_changes_follow_prior_delivery_and_share_cooldown_with_new_jobs(db, monkeypatch):
    seen = []
    outcomes = iter([("accepted", 0), ("deferred", 90), ("uncertain", 0), ("accepted", 0)])

    def notify(text):
        seen.append(text)
        return monitor_delivery.Delivery(*next(outcomes))

    monkeypatch.setattr(monitor_delivery, "deliver", notify)
    observe(0)
    original = posting(1,T+60)
    observe(60, original)
    assert deliver(db,T+60) == "accepted"
    observe(120, dict(original, title="Backend Engineer I"))
    assert deliver(db,T+120) == "deferred"
    assert "Software Engineer I → Backend Engineer I" in seen[-1]
    observe(180, dict(original, title="Platform Engineer I"))
    assert deliver(db,T+180) is None
    assert deliver(db,T+210) == "uncertain"
    assert deliver(db,T+220) is None
    new, old = monitor.status_report()["changes"]
    assert old["status"] == "superseded" and new["status"] == "uncertain"
    observe(240)
    observe(300)
    assert deliver(db,T+300) is None
    monitor_changes.resolve(db, new["id"], False, T+300)
    assert deliver(db,T+301) == "accepted"
    assert "Absent in two" in seen[-1] and len(seen) == 4
    assert monitor.status_report()["recent"][0]["state"] == "sent"
    assert monitor.status_report()["changes"][0]["accepted"] == T+301


def test_preview_changes_do_not_leak_to_telegram(db, monkeypatch):
    monkeypatch.setattr(monitor_delivery, "deliver", lambda text: monitor_delivery.Delivery("accepted"))
    observe(0)
    observe(60, posting(1,T+60))
    assert deliver(db,T+60) == "accepted"
    observe(120, posting(1,T+60, location="New location"), notify=False)
    assert deliver(db,T+120) is None
    assert monitor.status_report()["changes"][0]["status"] == "local"


def test_bengaluru_tech_all_levels_city_filter_and_scope_switch(db):
    scope = "bengaluru_tech"
    state.start(db, monitor.Settings((SRC,), "preview", False, scope), T)
    observe(0, scope=scope)
    roles = [posting(i, T+60, title, loc) for i, (title,loc) in enumerate([
        ("Data Scientist", "Bangalore Urban"), ("Senior QA Engineer", "BLR, India"),
        ("ML Engineer", "Bengaluru (Hybrid)"), ("QA Engineer", "Mumbai"),
        ("Software Sales", "Bengaluru"), ("Chief of Staff", "Bangalore")])]
    observe(60, *roles, scope=scope)
    report = monitor.status_report()
    assert report["scope"] == scope
    assert {r["title"] for r in report["recent"]} == {"Data Scientist", "Senior QA Engineer", "ML Engineer"}
    roles[3]["location"]["name"] = "Bengaluru"
    observe(120, *roles, scope=scope)
    assert len(monitor.status_report()["recent"]) == 4
    state.start(db, monitor.Settings((SRC,), "telegram", False), T+130)
    # Still-valid pending matches survive. QA-only discoveries are retired.
    assert [r["title"] for r in monitor.status_report()["recent"]] == ["ML Engineer"]


def test_board_control_is_local_strict_atomic_and_stale_safe(tmp_path, browser_client):
    initial = browser_client.get(URL).json()
    selection = {k: v for k, v in initial.items() if k not in ("registry","pages")}
    assert selection["boards"] == monitor.DEFAULT_BOARDS
    assert not (tmp_path / "private").exists()
    assert browser_client.post(URL, json=selection).status_code == 403
    assert browser_client.post(URL, headers={**HEADERS, "origin":"https://example.org"},
                               json=selection).status_code == 403
    for bad in [{}, {"unknown": 1}, {SRC.board: True}, {SRC.board: 0}, {SRC.board: 1441}]:
        assert browser_client.post(URL, json=dict(selection, boards=bad), headers=HEADERS).status_code == 422
    saved = dict(selection, boards={SRC.board:7}, scope="bengaluru_tech", change_alerts=True)
    assert browser_client.post(URL, json=saved, headers=HEADERS).status_code == 200
    assert browser_client.post(URL, json=selection, headers=HEADERS).status_code == 409
    settings = monitor.load_settings()
    assert settings.sources[0].seconds == 420 and settings.change_alerts
    assert settings.scope == "bengaluru_tech" and not watch.STATE.exists()
    path = tmp_path / "private/monitor.json"
    path.write_text('{"unknown":"keep me"}')
    assert browser_client.get(URL).status_code == 503
    assert browser_client.post(URL, json=saved, headers=HEADERS).status_code == 503
    assert json.loads(path.read_text()) == {"unknown":"keep me"}


def test_services_explicit_only_independent_and_redacted(monkeypatch, capsys):
    stop = Event()
    calls = []
    monkeypatch.setattr(collection, "run_due", lambda **kw: calls.append(kw["sources"]))

    def fail():
        calls.append("authorized")
        raise ValueError("private")

    monkeypatch.setattr(approvals, "worker_tick", fail)
    for option in ("--preview", "--once"):
        assert monitor.main(["run",option,"--with-applications"]) == 1
    assert not calls
    monitor.service_tick("collection", stop)
    monitor.service_tick("applications", stop)
    stop.set()
    monitor.service_tick("applications", stop)
    assert set(calls[0]) == {"instagram","gmail","telegram"}
    assert calls[1:] == ["authorized"] and "private" not in capsys.readouterr().out


def test_browser_settings_filter_submit_and_fit(browser_client, chromium):
    playwright = pytest.importorskip("playwright.sync_api")
    errors = []

    def serve(route):
        request = route.request
        assert request.url.startswith(LOCAL + "/")
        result = browser_client.request(request.method, urlsplit(request.url).path,
                                        headers=request.headers, content=request.post_data_buffer)
        route.fulfill(status=result.status_code, content_type=result.headers.get("content-type"),
                      body=result.content)

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium, args=["--disable-gpu"])
        page = browser.new_page()
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", serve)
        page.goto(LOCAL + "/monitor")
        page.get_by_role("button", name="Edit coverage").click()
        search = page.get_by_label("Search employers or boards")
        search.fill("hackerrank")
        assert page.locator(".board-list > div:visible").count() == 1
        page.get_by_label("HackerRank interval in minutes").fill("7")
        page.get_by_label("Match scope").select_option("bengaluru_tech")
        for theme in ("light","dark"):
            page.evaluate("v => document.documentElement.dataset.theme = v", theme)
            for width in (1366, 820, 375, 320):
                page.set_viewport_size({"width": width, "height": 800})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert page.locator("#coverage-dialog").evaluate("e => e.scrollWidth <= e.clientWidth+1")
        page.get_by_role("button", name="Save coverage").click()
        playwright.expect(page.locator("#saved")).to_contain_text("Coverage saved")
        page.get_by_role("button", name="Edit coverage").click()
        playwright.expect(page.get_by_label("HackerRank interval in minutes")).to_have_value("7")
        page.keyboard.press("Escape")
        assert not page.locator("#coverage-dialog").is_visible()
        assert not errors
        browser.close()
    options = browser_client.get(URL).json()
    assert options["scope"] == "bengaluru_tech" and options["boards"][SRC.board] == 7


def test_five_minute_coalescing_and_flapping_posting(db, monkeypatch):
    texts = []
    monkeypatch.setattr(monitor_delivery, "deliver", lambda text:
                        texts.append(text) or monitor_delivery.Delivery("accepted"))
    original = posting(1,T+60)
    observe(0)
    observe(60, original)
    assert deliver(db,T+60) == "accepted"
    observe(120,dict(original,title="Backend Engineer I"))
    assert deliver(db,T+120) == "accepted"
    for seconds in (180,240,300,360):
        observe(seconds,dict(original,title=f"Software Engineer I – role {seconds}"))
        assert deliver(db,T+seconds) is None
    assert deliver(db,T+420) == "accepted"
    events = monitor.status_report()["changes"]
    assert [event["status"] for event in events] == ["sent","superseded","superseded","superseded","sent"]
    assert "role 360" in texts[-1] and len(texts) == 3


def test_run_executes_only_opted_in_background_service(db, monkeypatch):
    stop = Event()
    calls = []

    def tick():
        calls.append("applications")
        stop.set()
        return {"state":"off"}

    monkeypatch.setattr(approvals, "worker_tick", tick)
    monkeypatch.setattr(collection, "run_due", lambda **kw: pytest.fail("unexpected collection"))
    monkeypatch.setattr(monitor, "_fetch", sample())
    timeout = Timer(5, stop.set)
    timeout.start()
    try:
        assert monitor.run(monitor.Settings((SRC,), "preview", False, applications=True), stop=stop) == 0
    finally:
        timeout.cancel()
    assert calls == ["applications"]
    report = monitor.status_report()
    assert report["state"] == "stopped" and report["applications"] and not report["collection"]
