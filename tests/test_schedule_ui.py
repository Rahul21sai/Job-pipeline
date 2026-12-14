"""Real browser regression for the Collection screen. Set CHROMIUM to a local browser."""

import os
import shutil
import socket
from threading import Event, Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

import pytest

from jobfinder import collection, config, connector_vault, inbox_sources
from jobfinder.web import app


def test_schedule_browser_save_pause_history_and_mobile(tmp_path, monkeypatch, offline_x_search):
    chromium = (
        os.environ.get("CHROMIUM") or shutil.which("chromium") or shutil.which("google-chrome")
    )
    if not chromium:
        pytest.skip("Set CHROMIUM to exercise the real browser fixture.")
    playwright = pytest.importorskip("playwright.sync_api")
    import uvicorn

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "fixture.db")
    monkeypatch.setattr(connector_vault, "directory", lambda: tmp_path / "credentials")
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", "fictional-browser-token")
    monkeypatch.setattr(collection, "POLL_SECONDS", 0.1)
    read = Event()

    def fake_source(http, query, limit):
        assert query == "backend fixture"
        read.set()
        return (
            inbox_sources.Signal("LinkedIn", "https://www.linkedin.com/jobs/view/123456/", "other"),
        )

    monkeypatch.setattr(inbox_sources, "x_signals", fake_source)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            with playwright.sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=chromium, args=["--disable-gpu"])
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                errors, externally_requested = [], []
                page.on("pageerror", lambda e: errors.append(str(e)))

                def route(request):
                    if urlsplit(request.request.url).hostname == "127.0.0.1":
                        request.continue_()
                    else:
                        externally_requested.append(request.request.url)
                        request.abort()

                page.route("**/*", route)
                page.clock.install()
                expect = playwright.expect
                edit = page.get_by_role("button", name="Edit X / Twitter schedule")
                with monkeypatch.context() as v1:
                    v1.setattr(config, "X_SEARCH_ENABLED", False)
                    page.goto(base + "/collection")
                    expect(page.locator("#schedules")).to_contain_text("V2")
                    expect(edit).to_have_count(0)
                    connector_vault.replace("x", {"JOBFINDER_X_BEARER_TOKEN": "fixture"})
                    page.goto(base + "/settings/connections#x")
                    expect(page.locator("#provider-state")).to_contain_text("V2")
                    for control in ("#credentials-form", "#edit", "#verify"):
                        expect(page.locator(control)).to_be_hidden()
                    page.locator("#forget").click()
                    page.locator("#confirm-forget").click()
                    expect(page.locator("#remove-section")).to_be_hidden()
                    assert not connector_vault.account("x")
                    assert not read.is_set()
                page.goto(base + "/collection")
                expect(page.locator(".schedule")).to_have_count(5)
                expect(
                    page.get_by_text("Run history will appear after the first collection.")
                ).to_be_visible()
                edit.click()
                query = page.get_by_label("Search query")
                interval = page.get_by_label("Interval in minutes")
                query.fill("backend fixture")
                interval.fill("45")
                page.get_by_role("button", name="Enable schedule").click()
                expect(page.locator(".schedule").filter(has=edit)).to_contain_text("Enabled")
                assert read.wait(5)
                deadline = monotonic() + 5
                while not any(r["state"] == "ok" for r in collection.status()["runs"]):
                    assert monotonic() < deadline
                    sleep(0.02)
                edit.click()
                query.fill("work in progress")
                interval.fill("60")
                with page.expect_response(
                    lambda r: r.url == base + "/api/collection" and r.request.method == "GET"
                ):
                    page.clock.fast_forward(30001)
                expect(page.locator("#receipts")).to_contain_text(
                    "Completed · 1 added / 1 observed"
                )
                expect(query).to_have_value("work in progress")
                expect(interval).to_have_value("60")
                for width in (390, 320):
                    page.set_viewport_size({"width": width, "height": 800})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    expect(page.get_by_role("button", name="Pause collection")).to_be_visible()
                page.get_by_role("button", name="Pause collection").click()
                expect(page.locator(".schedule").filter(has=edit)).to_contain_text("Paused")
                page.reload()
                edit.click()
                expect(query).to_have_value("backend fixture")
                expect(interval).to_have_value("45")
                expect(page.locator("#receipts")).to_contain_text("1 added")
                assert not errors
                assert not externally_requested
                browser.close()
        finally:
            server.should_exit = True
            thread.join(5)
