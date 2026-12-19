"""Offline resource directory, source provenance and action boundaries."""

import csv
from html import unescape
import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, resource_library as library
from jobfinder.web import app
from tests.test_home_dashboard import chromium as chromium


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "unused.db")
    monkeypatch.setattr(library, "_checks", lambda: {})
    monkeypatch.setattr(library.adzuna, "configured", lambda: False)
    monkeypatch.setattr(library.careerjet, "configured", lambda: False)
    with TestClient(app, base_url="http://localhost") as browser:
        yield browser
    assert not config.DB_PATH.exists()


def test_resource_directory_routes(client):
    assert 'id="finder"' in client.get("/openings").text
    assert client.get("/api/openings?scope=unsupported").status_code == 422
    assert client.get("/api/openings?posted_days=-1").status_code == 422
    assert client.get("/api/openings").json()["count"] == 0
    html = client.get("/resources")
    assert html.status_code == 200 and 'href="/resources" aria-current="page"' in html.text
    assert 'href="/coverage"' in html.text and "/* LOGIC */" not in html.text
    assert client.get("/api/resources?group=unlisted").status_code == 404
    assert client.post("/api/resources", json={}).status_code == 405
    assert client.get("/api/resources?offset=invalid").status_code == 422


def test_openings_delivered_before_browser_search(client, monkeypatch):
    from jobfinder import employer_jobs

    job = dict(company="A&B", source="Employer board", location="Bengaluru",
               title='<script>alert("test")</script>', url="https://example.org/job/123?a=b&c=d")

    def search(*args, preview):
        assert preview is True
        assert args == ("developer", "all", "", 0, True, 0, False)
        return {"items": [job], "count": 1}

    monkeypatch.setattr(employer_jobs, "search", search)
    page = client.get("/openings?india=true&q=developer")
    assert page.status_code == 200 and "no-store" in page.headers["cache-control"]
    assert '<ol id="results"><li>' in page.text
    assert '<h3><a href="https://example.org/job/123?a=b&amp;c=d"' in page.text
    assert "A&amp;B" in page.text and job["title"] not in page.text
    payload = page.text.partition('data-initial="')[2].split('"', 1)[0]
    assert json.loads(unescape(payload))["items"] == [job]


def test_openings_delayed_index_has_retry(client, monkeypatch):
    from jobfinder import employer_jobs

    def delayed(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(employer_jobs, "search", delayed)
    page = client.get("/openings")
    assert page.status_code == 200 and 'id="retry"' in page.text and 'data-initial="' not in page.text
    response = client.get("/api/openings")
    assert response.status_code == 503 and response.headers["retry-after"] == "3"


def test_openings_preview_is_explicit_during_a_slow_rebuild(client, monkeypatch):
    from jobfinder import employer_jobs

    def rebuilding(*args, preview=False, **kwargs):
        if not preview:
            raise TimeoutError
        return {"count": 1, "refreshing": True}

    monkeypatch.setattr(employer_jobs, "search", rebuilding)
    assert client.get("/api/openings").status_code == 503
    response = client.get("/api/openings", headers={"X-RoleTrail-Preview": "1"})
    assert response.json() == {"count": 1, "refreshing": True}
    assert "no-store" in response.headers["cache-control"]


def test_register_matches_source_files(client):
    def read(name):
        path = config.ROOT / "resources" / (name + ".csv")
        with path.open(encoding="utf-8-sig", newline="") as source:
            return list(csv.DictReader(source))

    companies = read("companies")
    expected = {
        "careers": sum(row["source_categories"] == "careers_link" for row in companies),
        "companies": len(companies), "register": len(read("resources")),
        "workflows": len(read("workflows")), "materials": len(read("source-materials")),
        "evidence": sum(len(read(name)) for name in ("historical-openings", "funding-signals", "board-checks")),
    }
    for group, total in expected.items():
        result = client.get("/api/resources", params={"group": group}).json()
        assert result["count"] == result["total"] == sum(result["categories"].values()) == total > 0
        assert result["offset"] == 0 and len(result["items"]) == min(result["limit"], total)
        assert set(result["groups"]) == set(expected) | {"portals"}
    categories = client.get("/api/resources?group=evidence").json()["categories"]
    assert categories["Past opening"] == len(read("historical-openings"))


def test_portal_import_and_search_scope(client, monkeypatch):
    monkeypatch.setattr(config, "HIMALAYAS_ENABLED", False)
    data = client.get("/api/resources").json()
    portals = {row["name"]: row for row in data["items"]}
    assert portals["Unstop"]["href"] == "/coverage"
    assert portals["Himalayas"]["category"] == "Optional feed"
    assert portals["Adzuna"]["category"] == "Needs credentials"
    assert portals["Careerjet"]["href"] == "/connections"
    assert portals["Wellfound"]["href"] == "/leads#signals"
    result = client.get("/api/resources", params={"category": "Saved page", "q": " JOBS in BlR "}).json()
    assert result["total"] == data["total"] and result["count"] == 1
    item = result["items"][0]
    assert item["name"] == "Jobs in BLR" and item["href"] == "/jobs/import"
    assert item["action"] == "Preview import"
    other = client.get("/api/resources", params={"q": "Jobs in BLR", "category": "Search feed"}).json()
    assert other["count"] == 0 and other["items"] == []


def test_pagination_never_loses_or_repeats_a_row(client):
    def query(offset):
        return client.get("/api/resources", params={"group": "workflows", "offset": offset}).json()

    first = query(-1)
    size = first["limit"]
    assert first["offset"] == 0 and first["total"] > size
    assert query(size + 1)["offset"] == size
    last = query(10**6)
    assert last["offset"] + len(last["items"]) == first["total"]
    rows = [item for start in range(0, first["total"], size) for item in query(start)["items"]]
    assert len(rows) == len({item["reference"] for item in rows}) == first["total"]


@pytest.mark.parametrize("unsafe", [
    "javascript:alert(1)", "data:text/html,unsafe", "file:///local/path", "//example.org",
    "http://example.org", "https://user:secret@example.org", "https://[bad", "https://bad name/",
    "https://localhost/", "https://127.0.0.1/", "https://[::1]/", "https://192.168.2.44/",
])
def test_clickable_primary_and_alternate_links_are_safe(unsafe):
    good = "https://jobs.example.org/careers"
    row = library._item("Sample", "Careers", "Review", unsafe, links=[unsafe, good])
    assert not row["url"] and row["links"] == [good]


def test_invalid_career_receipts_do_not_erase_good_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    path = tmp_path / "private" / "career-links.jsonl"
    path.parent.mkdir()
    good = {"company": "Example", "url": "https://example.org/jobs", "state": "No board link",
            "boards": [], "checked_at": "2026-12-15T02:00:00Z"}
    bad = {"company": "Other", "url": "https://other.example.org/jobs"}
    path.write_text("\n".join([json.dumps(good), json.dumps(bad), "{broken"]), encoding="utf-8")
    receipts = library._checks()
    assert (good["company"], good["url"]) in receipts
    assert (bad["company"], bad["url"]) not in receipts


def test_review_flags_override_detected_board(client, monkeypatch):
    url = "https://example.org/careers"
    example = dict(company="Example", lead_url=url, aliases="", alternate_urls="",
                   source_categories="careers_link", review_flags="")
    monkeypatch.setattr(library, "_csv", lambda _: [example])
    monkeypatch.setattr(library.board_registry, "_entries", lambda *_: [{"ats": "lever", "slug": "example"}])
    monkeypatch.setattr(library, "_checks", lambda: {
        ("Example", url): {"state": "Found", "boards": ["lever:example"], "checked_at": "2026-12-15"}
    })
    row = client.get("/api/resources?group=careers").json()["items"][0]
    assert row["category"] == "Connected" and row["href"] == "/coverage"
    example["review_flags"] = "shared_domain"
    row = client.get("/api/resources?group=careers").json()["items"][0]
    assert row["category"] == "Review identity" and not row["href"]


def test_hosted_cannot_browse_local_resources(monkeypatch):
    origin = "https://roletrail.example"
    for name, value in {
        "JF_HOSTED": "1", "JF_AUTH_MODE": "vercel", "VERCEL": "1",
        "JF_VERCEL_PROTECTION": "all", "JF_ALLOWED_ORIGINS": origin,
        "TURSO_DATABASE_URL": "libsql://fixture.invalid", "TURSO_AUTH_TOKEN": "fixture-only",
    }.items():
        monkeypatch.setenv(name, value)
    hosted = TestClient(app, base_url=origin)
    for route in ("/resources", "/api/resources", "/coverage", "/api/coverage",
                  "/search", "/api/search", "/api/search/status", "/openings", "/api/openings"):
        assert hosted.get(route).status_code == 404
    assert hosted.post("/api/coverage", headers={"X-RoleTrail": "local"}).status_code == 404


@pytest.mark.parametrize("width", [390, 1440])
def test_resource_browser_uses_only_local_directory(client, chromium, tmp_path, width):
    html = client.get("/resources").text
    mock = """<script>
    history.replaceState = () => {};
    globalThis.fetch = async url => {
      if (!url.startsWith('/api/resources?')) throw Error('unexpected request');
      const args = new URLSearchParams(url.split('?')[1]);
      const offset = Number(args.get('offset')), empty = args.get('q') === 'missing';
      return Response.json({
        groups: {portals:'Portals',companies:'Companies'}, categories:{Manual:2},
        total:2,count:empty?0:2,limit:1,offset,items:empty?[]:[{
          name: offset ? 'Second' : '<b>Sample</b>', category:'Manual', note:'Check details',
          url:'https://example.org/', links:[], href:'/leads#signals', action:'Review'
        }]
      });
    };
    </script>"""
    verify = """<pre id="fixture-status" hidden></pre><script>
    (async () => {
      const find = s => document.querySelector(s), wait = ms => new Promise(r => setTimeout(r,ms));
      const check = (ok, name) => { if (!ok) throw Error(name); };
      await wait(50);
      check(!find('#list b') && find('#list strong').textContent === '<b>Sample</b>', 'escaping');
      check(find('#list a').rel.includes('noreferrer'), 'external link privacy');
      check(document.documentElement.scrollWidth <= document.documentElement.clientWidth, 'layout overflow');
      find('#next').click();
      await wait(50);
      check(find('#list strong').textContent === 'Second' && find('#next').disabled,'pagination');
      find('#search').value = 'missing';
      find('#search').dispatchEvent(new Event('input'));
      await wait(230);
      check(!find('#empty').hidden && find('.pages').hidden,'empty state');
      find('#clear').click();
      await wait(50);
      check(find('#empty').hidden && find('#prev').disabled,'reset');
      find('#fixture-status').textContent = 'PASS';
    })().catch(e => document.querySelector('#fixture-status').textContent = e.message);
    </script>"""
    fixture = tmp_path / "resources.html"
    fixture.write_text(html.replace("<body>", "<body>" + mock).replace("</body>", verify + "</body>"),
                       encoding="utf-8")
    result = subprocess.run([
        chromium, "--headless", "--disable-background-networking", "--disable-component-update",
        "--no-first-run", "--no-sandbox", "--disable-gpu", f"--user-data-dir={tmp_path / 'profile'}",
        f"--window-size={width},844", "--virtual-time-budget=2000", "--dump-dom", fixture.as_uri(),
    ], capture_output=True, text=True, encoding="utf-8", timeout=40)
    assert result.returncode == 0, result.stderr
    status = result.stdout.partition('<pre id="fixture-status"')[2].partition(">")[2].partition("</pre>")[0]
    assert status == "PASS", status or "Missing fixture result"


@pytest.mark.parametrize("width", [390, 1440])
def test_openings_browser(client, chromium, tmp_path, width):
    # Exercise cold startup and a complete first page without a second request.
    from jobfinder.coverage_ui import openings_page
    initial = dict(count=2, employers=3, with_jobs=1, limit=1, offset=0, groups={"all": 2, "details": 2},
                   items=[dict(company="Example", title="<b>Engineer</b>", location=None,
                               source="Verified job page", url="https://example.org/jobs/123",
                               first_seen="2026-12-15", last_seen="2026-12-15")])
    html = openings_page(initial if width == 1440 else None)
    mock = """<script>
    history.pushState = () => {};
    let searches = 0;
    globalThis.fetch = async url => {
        searches++;
        if (!url.startsWith('/api/openings?')) throw Error('unexpected request');
        const args = new URLSearchParams(url.split('?')[1]);
        const empty = args.get('india') === 'true';
        const offset = Number(args.get('offset'));
        return Response.json({count:empty?0:2, employers:3, with_jobs:1, limit:1, offset,
          items:empty?[]:[{company:'Example', title:offset?'Second':'<b>Engineer</b>',
          source:'Verified job page', url:'https://example.org/jobs/123',
          first_seen:'2026-12-15', last_seen:'2026-12-15'}],groups:{all:2,details:2}});
    };
    </script>"""
    verify = """<pre id="fixture-status" hidden></pre><script>
    (async () => {
      const find = s => document.querySelector(s), wait = () => new Promise(r => setTimeout(r,60));
      const check = (ok, name) => { if (!ok) throw Error(name); };
      await wait();
      check(searches === EXPECTED_SEARCHES, 'initial search count');
      check(!find('#results b') && find('#results h3').textContent === '<b>Engineer</b>', 'escaping');
      check(find('#results a').rel.includes('noreferrer'), 'privacy');
      check(document.documentElement.scrollWidth <= document.documentElement.clientWidth, 'layout overflow');
      const normalSearch = globalThis.fetch;
      globalThis.fetch = async (url, options) => {
        check(options.headers['X-RoleTrail-Preview'] === '1', 'preview opt-in');
        const previous = await (await normalSearch(url)).json();
        return Response.json({...previous, refreshing:true});
      };
      find('#next').click();
      await wait();
      check(find('#results h3').textContent === 'Second' && find('#next').disabled, 'paging');
      check(find('#total').textContent.includes('Saved results') && find('#error').hidden, 'busy preview');
      globalThis.fetch = normalSearch;
      find('.choices a:nth-child(3)').click();
      await wait();
      check(find('#heading').textContent === 'Verified job pages', 'source filter');
      find('#posted').value = '7';
      find('#posted').dispatchEvent(new Event('change'));
      await wait();
      check(!find('#filter-note').hidden && find('.choices a').href.includes('posted_days=7'), 'dates');
      find('#early').click();
      await wait();
      check(find('.choices a').href.includes('early=true'), 'early careers');
      find('#india').click();
      await wait();
      check(!find('.empty').hidden && !find('#results li'), 'India filter');
      // Simulate a stalled connection that ignores abort, followed by a successful retry.
      const respond = globalThis.fetch, pause = globalThis.setTimeout;
      globalThis.setTimeout = (f,ms,...a) => pause(f,ms === 15000 ? 100 : ms === 3000 ? 30 : ms,...a);
      let finish;
      globalThis.fetch = url => new Promise(resolve => { finish = () => resolve(respond(url)); });
      find('#india').click();
      await wait();
      check(find('#results').getAttribute('aria-busy') === 'true','pending search');
      await wait();
      check(!find('#error').hidden && !find('#results').hasAttribute('aria-busy'), 'timeout');
      globalThis.fetch = respond;
      find('#retry').click();
      await wait();
      check(find('#error').hidden && find('#results h3'), 'retry');
      const stale = finish;
      globalThis.fetch = () => new Promise(() => {});
      find('#india').click();
      await wait();
      check(find('#results li'), 'pending search keeps cards');
      await wait();
      check(!find('#error').hidden && find('#results li'), 'failed search keeps cards');
      globalThis.fetch = respond;
      find('#retry').click();
      await wait();
      stale();
      await wait();
      check(!find('.empty').hidden && !find('#results li'), 'late response ignored');
      let attempts = 0;
      globalThis.fetch = async url => ++attempts === 1 ? new Response(null,{status:503}) : respond(url);
      find('#india').click();
      await wait();
      check(attempts === 2 && find('#results li') && find('#error').hidden, 'automatic retry');
      // A catalog rebuild that takes more than three retries used to leave
      // the page permanently stuck with the preceding filter's results.
      globalThis.setTimeout = (f,ms,...a) => pause(f, ms===30000 || ms===3000 ? 10 : ms, ...a);
      attempts = 0;
      globalThis.fetch = async url => ++attempts <= 4 ? new Response(null,{status:503}) : respond(url);
      find('#india').click();
      await new Promise(r => pause(r,120));
      check(attempts === 5 && !find('#results li') && find('#error').hidden, 'long import recovery');
      find('#fixture-status').textContent='PASS';
    })().catch(e=>document.querySelector('#fixture-status').textContent=String(e));
    </script>"""
    verify = verify.replace("EXPECTED_SEARCHES", "0" if width == 1440 else "1")
    fixture = tmp_path / "openings.html"
    fixture.write_text(html.replace("<body>", "<body>" + mock).replace("</body>", verify + "</body>"),
                       encoding="utf8")
    result = subprocess.run([
        chromium, "--headless", "--disable-gpu", f"--user-data-dir={tmp_path / 'profile'}",
        f"--window-size={width},844", "--virtual-time-budget=2000", "--dump-dom", fixture.as_uri(),
    ], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    status = result.stdout.partition('<pre id="fixture-status"')[2].partition(">")[2].partition("</pre>")[0]
    assert status == "PASS", status or "Missing fixture result"
