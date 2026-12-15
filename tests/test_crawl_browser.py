"""No Chromium process, DNS lookup or external connection is needed for these checks."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from jobfinder import crawl_browser as renderer

HOST = "careers.example.org"
URL = "https://" + HOST + "/careers"
IP = "93.184.216.34"


@pytest.mark.parametrize("url", [
    "http://example.org/jobs", "https://127.0.0.1/jobs", "https://site.local/jobs",
    "https://user@example.org/jobs", "https://example.org:8443/jobs", "https://x.com/jobs",
    URL + "/../auth", URL + "/%2e%2e/foo", URL + "/gtm.js", URL + "/submit",
    URL + "?api_key=bad", URL + "?access%5Ftoken=bad", URL + "?next=/jobs",
    URL + "?email=user%40example.org", URL + "?key=bad", URL + "?target=https%3A%2F%2Fother.org",
])
def test_unsafe_address_is_rejected(url):
    with pytest.raises(ValueError):
        renderer._host(url)


@pytest.mark.parametrize("other", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::1",
                                    "::ffff:93.184.216.34", "224.0.0.1"])
def test_dns_rejects_mixed_networks(monkeypatch, other):
    async def check():
        answers = [(None, None, None, None, (ip, 443)) for ip in (IP, other)]
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", AsyncMock(return_value=answers))
        with pytest.raises(ValueError):
            await renderer._address(HOST)
    asyncio.run(check())


def request(path, kind="script", method="GET"):
    return SimpleNamespace(url=URL + path, method=method, resource_type=kind)


def test_only_approved_assets_use_pinned_get_without_cookies():
    pytest.importorskip("protego")
    calls = []

    def respond(req):
        assert req.url.host == IP and req.headers["Host"] == HOST
        assert req.extensions["sni_hostname"] == HOST and req.method == "GET"
        assert "cookie" not in req.headers and "authorization" not in req.headers
        calls.append(req.url.path)
        mime, data, code = {
            "/robots.txt": ("text/plain", b"User-agent: *\nDisallow: /careers/private", 200),
            "/careers/bundle.js": ("application/javascript", b"void 0", 200),
            "/careers/jobs": ("application/json", b"[]", 200),
            "/careers/bad.js": ("text/html", b"oops", 200),
            "/careers/moved.js": ("text/javascript", b"", 302),
            "/careers/busy.js": ("text/javascript", b"", 429),
        }[req.url.path]
        return httpx.Response(code, stream=httpx.ByteStream(data), headers={
            "Content-Type": mime, "Set-Cookie": "session=bad", "Location": "https://other.org"})

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            assets = renderer._Assets(client, HOST, IP)
            await assets.prepare(URL)
            assert (await assets.resource(request("/bundle.js")))[0] == b"void 0"
            assert (await assets.resource(request("/jobs?page=2", "fetch")))[0] == b"[]"
            external = request("/bundle.js")
            external.url = "https://other.example.org/app.js"
            for denied in (external, request("/private.js"), request("/jobs", "xhr", "POST"),
                           request("/jobs", "image"), request("/track.js"), request("/profile", "fetch"),
                           request("/profile.json", "fetch"), request("/unrelated", "xhr")):
                with pytest.raises(ValueError):
                    await assets.resource(denied)
            assert len(calls) == 3
            for path in ("/bad.js", "/moved.js", "/busy.js", "/bundle.js"):
                with pytest.raises(ValueError):
                    await assets.resource(request(path))
            assert len(calls) == 6 and assets.limited
    asyncio.run(check())


def test_document_is_fulfilled_once_and_further_navigation_and_sockets_are_denied(monkeypatch):
    async def check():
        context = SimpleNamespace(new_page=AsyncMock(), route=AsyncMock(), route_web_socket=AsyncMock())
        page = context.new_page.return_value
        page.main_frame = object()
        page.content = AsyncMock(return_value="<html>Loaded</html>")
        assets = SimpleNamespace(resource=AsyncMock(), limited=False)

        async def navigate(url, **_):
            route_handler = context.route.await_args.args[1]
            route = SimpleNamespace(request=request("", "document"), abort=AsyncMock(), fulfill=AsyncMock())
            route.request.frame = page.main_frame
            await route_handler(route)
            assert route.fulfill.await_args.kwargs["body"] == "<html>Capture</html>"
            assert "form-action 'none'" in route.fulfill.await_args.kwargs["headers"]["Content-Security-Policy"]
            await route_handler(route)
            route.request.url = URL + "/other"
            await route_handler(route)
            assert route.abort.await_count == 2
            socket_route = SimpleNamespace(close=AsyncMock())
            await context.route_web_socket.await_args.args[1](socket_route)
            socket_route.close.assert_awaited_once()

        page.goto = navigate
        monkeypatch.setattr(renderer.asyncio, "sleep", AsyncMock())
        assert await renderer._render(context, URL, "<html>Capture</html>", assets) == "<html>Loaded</html>"
        assets.resource.assert_not_awaited()
    asyncio.run(check())


@pytest.mark.parametrize("cancel", [False, True])
def test_pending_routes_drained_before_client_close_and_late_callbacks_blocked(cancel):
    async def check():
        context = SimpleNamespace(new_page=AsyncMock(), route=AsyncMock(), route_web_socket=AsyncMock())
        page = context.new_page.return_value
        page.main_frame, page.url = object(), URL
        page.content = AsyncMock(return_value="<html>Partial job list</html>")
        waiting, forever = asyncio.Event(), asyncio.Event()
        lock = asyncio.Lock()
        started, ended, callbacks = [], [], []

        async def resource(req):
            started.append(req.url)
            try:
                if len(started) == 24:
                    waiting.set()
                async with lock:
                    await forever.wait()
            finally:
                ended.append(req.url)

        assets = SimpleNamespace(resource=resource, limited=False)

        async def navigate(*args, **kwargs):
            handler = context.route.await_args.args[1]
            main = request("", "document")
            main.frame = page.main_frame
            await handler(SimpleNamespace(request=main, fulfill=AsyncMock()))
            for i in range(24):
                route = SimpleNamespace(request=request(f"/{i}.js"), abort=AsyncMock(
                    side_effect=renderer._BrowserError("Target closed")))
                callbacks.append(asyncio.create_task(handler(route)))
            await waiting.wait()
            if cancel:
                await forever.wait()
            raise renderer._NavigationTimeout("Waiting for a slow script")

        page.goto = navigate
        task = asyncio.create_task(renderer._render(context, URL, "<html>Capture</html>", assets))
        await waiting.wait()
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            assert await task == "<html>Partial job list</html>"
        assert len(started) == len(ended) == 24
        await asyncio.gather(*callbacks)
        late = SimpleNamespace(request=request("/late.js"), abort=AsyncMock(side_effect=RuntimeError("closed")))
        await context.route.await_args.args[1](late)
        late.abort.assert_awaited_once()
        assert len(started) == 24
    asyncio.run(asyncio.wait_for(check(), 3))


def test_timeout_never_returns_a_different_page():
    async def check():
        context = SimpleNamespace(new_page=AsyncMock(), route=AsyncMock(), route_web_socket=AsyncMock())
        page = context.new_page.return_value
        page.url = "about:blank"
        page.main_frame = object()

        async def navigate(*args, **kwargs):
            main = request("", "document")
            main.frame = page.main_frame
            await context.route.await_args.args[1](SimpleNamespace(request=main, fulfill=AsyncMock()))
            raise renderer._NavigationTimeout("No document committed")

        page.goto = navigate
        with pytest.raises(renderer._NavigationTimeout):
            await renderer._render(context, URL, "<html>Capture</html>", SimpleNamespace(limited=False))
        page.content.assert_not_awaited()
    asyncio.run(check())
