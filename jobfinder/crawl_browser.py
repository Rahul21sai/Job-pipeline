"""Render a captured employer page in a temporary browser. No RoleTrail imports.

Chromium runs offline. The only outbound requests are the public, credential-free
HTTPS reads performed here for robots.txt, scripts and job data.
"""
from __future__ import annotations

import asyncio
from contextlib import suppress
from ipaddress import ip_address
import re
import socket
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx

try:
    from playwright.async_api import Error as _BrowserError, TimeoutError as _NavigationTimeout
except ImportError:  # Browser-free fixtures use the regular workspace environment.
    _BrowserError = RuntimeError
    _NavigationTimeout = TimeoutError

_AGENT = "RoleTrail"
_MAX = 2 * 1024 * 1024
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_BLOCKED = ("localhost", "local", "internal", "home.arpa", "onion", "localdomain",
            "linkedin.com", "lnkd.in", "facebook.com", "instagram.com", "x.com",
            "twitter.com", "t.me", "telegram.org", "whatsapp.com", "reddit.com",
            "naukri.com", "instahyre.com", "indeed.com", "glassdoor.com", "wellfound.com",
            "indeed.co.in", "glassdoor.co.in", "jobsinblr.in", "cutshort.io", "t.co", "uber.com",
            "startupsmap.co.in", "ycombinator.com", "jobs24x.com", "rozgarjobs.in",
            "theantijobboard.com", "inroad.work", "hiringrightnow.com", "gogetjob.fit")
_DENY = re.compile(
    r"(?:^|[/._-])(?:analytics|telemetry|pixel|beacon|track(?:er|ing)?|collect|metrics|"
    r"hotjar|clarity|gtm|gtag|segment|sentry|datadog|marketing|doubleclick|tagmanager|"
    r"login|logout|register|signin|signup|oauth|auth|admin|session|account|users?|profiles?|"
    r"apply|applications?|submit|upload|forms?|unsubscribe|delete|send|callback|"
    r"redirect|download|contact)(?:$|[/._-])", re.I)
_PARAM = re.compile(r"token|password|secret|session|auth|cookie|email|signature|redirect|api[_-]?key|"
                    r"callback|return|utm_|^(?:code|key|url|uri|next|action|nonce|sig|gclid|fbclid)$", re.I)
_JOBS = re.compile(r"job|career|vacanc|posting|opening|position|listing|requisition|role|search", re.I)
_CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; worker-src 'none'; form-action 'none'; base-uri 'self'; "
        "sandbox allow-scripts allow-same-origin")


def _host(url):
    if (not isinstance(url, str) or len(url) > 2048 or not url.isascii()
            or re.search(r"[\x00-\x20\x7f\\#]", url)):
        raise ValueError("Expected a public employer URL.")
    parts = urlsplit(url)
    host = parts.netloc.lower()
    path = unquote(parts.path)
    if (parts.scheme != "https" or len(host) > 253 or not _HOST.fullmatch(host)
            or any(host == item or host.endswith("." + item) for item in _BLOCKED)
            or _DENY.search(path) or re.search(r"[\x00-\x1f\\%?#@]|(?:^|/)\.\.?(?:/|$)", path)
            or "//" in path):
        raise ValueError("Unsupported employer address.")
    for key, value in parse_qsl(parts.query, keep_blank_values=True, max_num_fields=24):
        if (not re.fullmatch(r"[\w.-]{1,64}", key) or _PARAM.search(key)
                or re.search(r"[:\\/%@#?&=\x00-\x1f]", value) or _DENY.search(value)):
            raise ValueError("Unsupported employer query.")
    return host


async def _address(host):
    answers = await asyncio.wait_for(
        asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM), 3)
    ips = [ip_address(item[4][0]) for item in answers]
    if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved
                      or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))
                      for ip in ips):
        raise ValueError("Employer DNS must resolve exclusively to public addresses.")
    return str(min(ips, key=lambda ip: ip.version))


class _Assets:
    """Use one validated address and serialize requests for each captured page."""

    def __init__(self, client, host, address):
        self.client, self.host, self.address = client, host, address
        self.lock = asyncio.Lock()
        self.remaining = 6 * 1024 * 1024
        self.requests = 32
        self.limited = False

    async def _read(self, url, kind):
        if self.client.is_closed:
            raise ValueError("Render has already ended.")
        if _host(url) != self.host:
            raise ValueError("External resource.")
        target = httpx.URL(url).copy_with(host=self.address)
        headers = {"Host": self.host, "User-Agent": _AGENT + "/1.0", "Accept-Encoding": "identity"}
        self.client.cookies.clear()
        async with self.client.stream("GET", target, headers=headers,
                                      extensions={"sni_hostname": self.host}) as response:
            if kind == "robots" and response.status_code in (404, 410):
                return b"", "text/plain"
            if response.status_code == 429:
                self.limited = True
            mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            allowed = {"robots": {"text/plain"}, "json": {"application/json"},
                       "script": {"text/javascript", "application/javascript", "application/x-javascript"}}
            if (response.status_code != 200 or mime not in allowed[kind]
                    or response.headers.get("content-encoding", "identity").lower() != "identity"):
                raise ValueError("Unsupported resource response.")
            body = bytearray()
            limit = 512_000 if kind == "robots" else _MAX
            async for chunk in response.aiter_raw(8192):
                self.remaining -= len(chunk)
                if self.remaining < 0 or len(body) + len(chunk) > limit:
                    raise ValueError("Resource exceeds the page budget.")
                body.extend(chunk)
            return bytes(body), mime

    async def prepare(self, url):
        from protego import Protego

        raw, _ = await self._read("https://" + self.host + "/robots.txt", "robots")
        self.policy = Protego.parse(raw.decode("utf-8-sig"))
        if not self.policy.can_fetch(url, _AGENT):
            raise ValueError("Robots disallow this page.")
        delay = self.policy.crawl_delay(_AGENT) or 0
        rate = self.policy.request_rate(_AGENT)
        if rate:
            if rate.start_time or rate.end_time or rate.requests < 1:
                raise ValueError("Robots request window needs review.")
            delay = max(delay, rate.seconds / rate.requests)
        if not 0 <= delay < 9:
            raise ValueError("Robots delay exceeds rendering budget.")
        self.delay = delay
        self.next_read = asyncio.get_running_loop().time() + delay

    async def resource(self, request):
        url = request.url
        if request.method != "GET" or _host(url) != self.host or not self.policy.can_fetch(url, _AGENT):
            raise ValueError("Resource not permitted.")
        path = unquote(urlsplit(url).path).lower()
        if request.resource_type == "script" and path.endswith((".js", ".mjs")):
            kind = "script"
        elif request.resource_type in ("xhr", "fetch") and (
                path.endswith(".json") or _JOBS.search(path.rstrip("/").rsplit("/", 1)[-1])):
            kind = "json"
        else:
            raise ValueError("Unsupported resource type.")
        async with self.lock:
            if self.limited or self.requests <= 0 or self.remaining <= 0:
                raise ValueError("Page resource limit reached.")
            self.requests -= 1
            loop = asyncio.get_running_loop()
            await asyncio.sleep(max(0, self.next_read - loop.time()))
            self.next_read = loop.time() + self.delay
            return await self._read(url, kind)


class Browser:
    def __init__(self):
        self._lock = asyncio.Lock()

    async def __aenter__(self):
        from playwright.async_api import async_playwright, Error

        self._pw = await async_playwright().start()
        options = dict(headless=True, chromium_sandbox=True, timeout=12000, args=[
            "--disable-background-networking", "--disable-component-update", "--disable-sync",
            "--disable-quic", "--host-resolver-rules=MAP * ~NOTFOUND",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
        try:
            try:
                self._browser = await self._pw.chromium.launch(**options)
            except Error:
                self._browser = await self._pw.chromium.launch(channel="chrome", **options)
        except BaseException:
            await self._pw.stop()
            raise
        return self

    async def __aexit__(self, *exc):
        try:
            await self._browser.close()
        finally:
            await self._pw.stop()

    async def render(self, url, captured_html):
        host = _host(url)
        parts = urlsplit(url)
        url = parts._replace(path=parts.path or "/").geturl()
        if not isinstance(captured_html, str) or not 0 < len(captured_html.encode("utf8")) <= _MAX:
            raise ValueError("Expected a bounded HTML capture.")
        async with self._lock, asyncio.timeout(10) as budget:
            async with httpx.AsyncClient(timeout=3, trust_env=False, follow_redirects=False) as client:
                assets = _Assets(client, host, await _address(host))
                await assets.prepare(url)
                context = await self._browser.new_context(
                    offline=True, service_workers="block", accept_downloads=False, permissions=[])
                try:
                    return await _render(context, url, captured_html, assets, deadline=budget.when() - 1)
                finally:
                    with suppress(_BrowserError):
                        await asyncio.wait_for(context.close(), 1)


async def _render(context, url, captured_html, assets, *, deadline=None):
    page = await context.new_page()
    served = False
    closing = False
    pending = set()

    async def serve(route):
        nonlocal served
        request = route.request
        if request.resource_type == "document":
            if (served or request.method != "GET" or request.frame != page.main_frame
                    or httpx.URL(request.url) != httpx.URL(url)):
                return await route.abort()
            served = True
            return await route.fulfill(status=200, body=captured_html, headers={
                "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": _CSP,
                "Referrer-Policy": "no-referrer", "X-DNS-Prefetch-Control": "off"})
        body, mime = await assets.resource(request)
        await route.fulfill(status=200, body=body, content_type=mime)

    async def route_request(route):
        # Playwright dispatches callbacks independently of goto(). Own just the
        # work that can touch HTTPX, leaving Playwright's event loop intact.
        if not closing:
            task = asyncio.create_task(serve(route))
            pending.add(task)
            try:
                return await task
            except asyncio.CancelledError:
                if not closing:
                    raise
            except (ValueError, httpx.HTTPError, OSError, RuntimeError, _BrowserError):
                pass
            finally:
                pending.discard(task)
        # A late callback can arrive after Chromium has discarded this route.
        with suppress(_BrowserError, RuntimeError):
            await route.abort()

    async def reject_socket(socket_route):
        with suppress(_BrowserError, RuntimeError):
            await socket_route.close()

    await context.route_web_socket("**/*", reject_socket)
    await context.route("**/*", route_request)
    try:
        loop = asyncio.get_running_loop()
        remaining = deadline - loop.time() if deadline is not None else 9
        try:
            await page.goto(url, wait_until="domcontentloaded",
                            timeout=max(1, min(6700, int(remaining * 1000))))
        except (_NavigationTimeout, TimeoutError):
            # Slow bundles may still leave usable DOM. Never return the initial
            # blank page or a different document in place of the capture.
            if not served or httpx.URL(page.url) != httpx.URL(url):
                raise
        else:
            await asyncio.sleep(1 if deadline is None else max(0, min(1, deadline - loop.time())))
        if not served or assets.limited:
            raise ValueError("Page could not be rendered within source limits.")
        html = await page.content()
        if not html or len(html.encode("utf8")) > _MAX:
            raise ValueError("Invalid rendered page size.")
        return html
    finally:
        # Close admission before taking a snapshot. No new asset request can
        # outlive the context or escape into the next employer's render.
        closing = True
        active = tuple(pending)
        for task in active:
            task.cancel()
        if active:
            await asyncio.gather(*active, return_exceptions=True)
