"""Exercise the rendered catalog against an isolated local RoleTrail workspace."""
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from jobfinder import catalog, config, store, watch
from jobfinder.discover.base import JobPosting
from jobfinder.profile import Profile
from jobfinder.web import app
from tests.test_home_dashboard import chromium as chromium


HARNESS = """
<pre id="fixture-status" hidden>RUNNING</pre>
<script>
(() => {
  const select = selector => document.querySelector(selector);
  const check = (condition, description) => {
    if (!condition) throw new Error(description);
  };
  const parameter = key => new URLSearchParams(location.search).get(key);
  const press = (field, value) => select(`[data-field="${field}"][data-value="${value}"]`).click();
  const choose = (field, value) => {
    const input = select('#' + field);
    input.value = value;
    input.dispatchEvent(new Event('change', {bubbles: true}));
  };
  const count = () => document.querySelectorAll('#cards article').length;
  const settled = () => select('#cards').getAttribute('aria-busy') === 'false';
  const summary = () => select('#result-summary').textContent.trim();
  async function until(description, assertion) {
    // The browser advances virtual time while the loopback server uses wall time.
    // Keep the five-second deadline, yielding more often for I/O and layout.
    for (let attempt = 0; attempt < 1000; attempt++) {
      if (assertion()) return;
      await new Promise(resolve => setTimeout(resolve, 5));
    }
    throw new Error(description + ' (' + location.search + ', ' + summary() + ')');
  }
  function checkViewport(section) {
    const {clientWidth, scrollWidth} = document.documentElement;
    check(expectedMobile ? clientWidth < 600 : clientWidth >= 1000, 'expected viewport active');
    check(scrollWidth <= clientWidth, section + ' fits viewport (' + clientWidth + ', ' + scrollWidth + ')');
  }
  async function verify() {
    if (sessionStorage.getItem('check-catalog-theme')) {
      check(document.documentElement.dataset.theme === 'dark', 'theme restored after reload');
      sessionStorage.removeItem('check-catalog-theme');
      return;
    }
    await until('personalized feed starts with one match', () => settled() && count() === 1);
    check(select('[data-value="for_you"]').getAttribute('aria-pressed') === 'true', 'For you active');
    check(select('#cards h3').textContent.includes('Backend Engineer'), 'expected personalized title');
    checkViewport('personalized feed');

    press('view', 'all');
    await until('broader feed and first page', () => settled() && count() === 24);
    check(parameter('view') === 'all' && summary() === '27 postings', 'all jobs state');
    if (!expectedMobile) {
      select('button[data-layout="grid"]').click();
      check(select('#cards').dataset.layout === 'grid', 'grid layout selected');
      checkViewport('grid layout');
    }
    const titles = document.querySelectorAll('#cards h3 a');
    titles[0].focus();
    titles[0].dispatchEvent(new KeyboardEvent('keydown', {bubbles:true, key:'ArrowDown'}));
    check(document.activeElement === titles[1], 'down moves to next title');
    titles[0].click();
    await until('ready to navigate in the drawer', () => select('#detail h1') && select('[data-step="1"]'));
    const firstId = parameter('job');
    select('#detail h1').dispatchEvent(new KeyboardEvent('keydown', {bubbles:true, key:'ArrowDown', altKey:true}));
    await until('second opening replaces the first', () => select('#detail h1') && parameter('job') !== firstId);
    check(select('#job-pager span').textContent === '2 / 24', 'page position matches selection');
    select('[data-back]').click();
    await until('one back returns to feed', () => settled() && !parameter('job') && count() === 24);
    check(!select('#panel-evidence'), 'private panel removed on close');
    choose('sort', 'title');
    await until('title sorting', () => settled() && select('#cards h3')?.textContent.includes('Backend Engineer'));
    check(parameter('sort') === 'title', 'sort in URL');
    select('[data-page="1"]').click();
    await until('second page contains the remaining listings', () => settled() && count() === 3);
    check(parameter('page') === '2', 'page in URL');
    history.back();
    await until('browser back restores the first page and sort', () => settled() && count() === 24);
    check(parameter('page') === null && select('#sort').value === 'title', 'restored controls');

    press('role_family', 'backend');
    await until('role category filters results', () => settled() && count() === 1);
    press('experience', 'entry');
    await until('experience filter keeps the entry role', () => settled() && count() === 1);
    check(parameter('experience') === 'entry', 'experience in URL');
    if (!select('#extra-filters').hidden) select('#filters-toggle').click();
    select('#filters-toggle').click();
    check(!select('#extra-filters').hidden && select('#filters-toggle').getAttribute('aria-expanded') === 'true',
      'additional filters expanded');
    choose('work_mode', 'remote');
    await until('incompatible filters show empty state', () => settled() && select('[data-reset]'));
    check(summary() === '0 postings', 'empty result count');
    checkViewport('expanded filters');
    select('[data-reset]').click();
    await until('clear restores first page', () => settled() && count() === 24);
    check(parameter('work_mode') === null && parameter('role_family') === null, 'filters cleared');

    const query = select('#query');
    query.focus();
    query.value = 'Backend ';
    query.dispatchEvent(new Event('input', {bubbles: true}));
    await until('first search word settles', () => parameter('q') === 'Backend' && settled() && count() === 1);
    check(query.value === 'Backend ', 'debounce preserves typed trailing space');
    query.value += 'Python';
    query.dispatchEvent(new Event('input', {bubbles: true}));
    await until('debounced search matches title and requirement',
      () => parameter('q') === 'Backend Python' && settled() && count() === 1);
    check(parameter('q') === query.value, 'search in URL');
    check(select('#cards h3').textContent.includes('<strong data-fixture>'), 'title text remains literal');
    check(!select('#cards [data-fixture]'), 'title markup is escaped');
    const jobLink = select('#cards h3 a');
    const detailUrl = new URL(jobLink.href);
    check(detailUrl.pathname === '/jobs' && detailUrl.searchParams.get('job')
      && detailUrl.searchParams.get('q') === 'Backend Python', 'job title links directly to detail with search context');
    jobLink.click();
    await until('job details open', () => !select('#detail').hidden && select('#detail h1'));
    check(document.activeElement === select('#detail h1'), 'detail heading focused');
    check(!select('#detail [data-fixture]'), 'detail markup is escaped');
    check(select('#detail h1').textContent.includes('<strong data-fixture>'), 'detail title remains literal');
    check(select('#detail [href^="https://jobs.lever.co/fixture/"]'), 'official posting link');
    check(select('#detail [href^="/workbench?job_id="]'), 'résumé workbench link');
    await until('private job review loaded', () => select('[data-evidence]'));
    select('[data-evidence]').click();
    check(select('#tab-evidence').getAttribute('aria-selected') === 'true' &&
      !select('#panel-evidence').hidden, 'evidence opens from summary');
    select('#tab-evidence').dispatchEvent(new KeyboardEvent('keydown', {bubbles:true,key:'ArrowRight'}));
    check(!select('#panel-referral').hidden && document.activeElement === select('#tab-referral'),
      'arrow selects and focuses the next tab');
    check(!select('#detail [data-fixture]'), 'review markup stays escaped');
    select('#tab-overview').click();
    check(!select('#panel-overview').hidden, 'overview returns');
    const teamLink = [...document.querySelectorAll('nav a[data-page="agent"]')]
      .find(link => link.getClientRects().length);
    check(teamLink && new URL(teamLink.href).searchParams.get('job') === parameter('job'),
      'visible agent navigation keeps the selected vacancy');
    check(parameter('job') && parameter('q') === 'Backend Python', 'detail keeps search context');
    checkViewport('job details');

    select('#detail [data-bookmark]').click();
    await until('bookmark saved', () => select('#detail [data-bookmark]').getAttribute('aria-pressed') === 'true');
    select('#detail [data-back]').click();
    await until('back link restores searched list', () => !select('#browse').hidden && settled() && count() === 1);
    check(teamLink.getAttribute('href') === '/agent', 'browsing the catalog clears the previous vacancy');
    check(document.activeElement === select('#cards h3 a'), 'focus returns to the job');
    check(parameter('job') === null && parameter('q') === 'Backend Python', 'search restored');
    history.forward();
    await until('browser forward reopens job', () => !select('#detail').hidden && select('#detail h1'));
    check(select('#detail [data-bookmark]').getAttribute('aria-pressed') === 'true', 'bookmark persisted');
    history.back();
    await until('browser back restores list', () => !select('#browse').hidden && settled());
    select('#saved').click();
    await until('saved catalog shows the pinned job', () => settled() && count() === 1);
    check(parameter('saved') === 'true' && select('#results-title').textContent === 'Saved jobs', 'saved state');
    check(select('#cards [data-bookmark]').getAttribute('aria-pressed') === 'true', 'saved card marked');
    select('#cards [data-bookmark]').click();
    await until('removing bookmark reloads saved results', () => settled() && summary() === '0 postings');
    check(count() === 0, 'removed card absent');
    if (!expectedMobile) {
      if (document.documentElement.dataset.theme === 'dark') select('#theme-toggle').click();
      select('#theme-toggle').click();
      check(document.documentElement.dataset.theme === 'dark' && localStorage.getItem('roletrail-theme') === 'dark',
        'theme applied and stored');
      sessionStorage.setItem('check-catalog-theme', 'true');
      location.reload();
      return new Promise(() => {});
    }
  }
  verify().then(() => { select('#fixture-status').textContent = 'PASS'; })
    .catch(error => { select('#fixture-status').textContent = 'FAILED ' + error.message; });
})();
</script>
"""


@pytest.mark.parametrize("width", [375, 1366])
def test_catalog_in_chromium(chromium, tmp_path, monkeypatch, width):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "catalog.db")
    monkeypatch.setattr(watch, "STATE", tmp_path / "monitor.db")
    monkeypatch.setattr(catalog, "load_profile", lambda: Profile(
        target_titles=["Backend Engineer"], locations=["India"],
        years_experience_start="2024-01-01", custom_search=True,
    ))
    backend = JobPosting(
        "lever:fixture", "Example Robotics", "Backend Engineer <strong data-fixture>", "India",
        "https://jobs.lever.co/fixture/backend", "Requirements: 2+ years of experience in Python.",
        workplace_type="Hybrid",
    )
    other_roles = [
        JobPosting("lever:fixture", f"Example Studio {number}", "Product Designer", "India",
                   f"https://jobs.lever.co/fixture/designer-{number}")
        for number in range(26)
    ]
    with store.session() as conn:
        store.upsert_job(conn, backend)
        store.save_market_catalog(conn, [backend, *other_roles],
                                  personal_fingerprints={backend.fingerprint})

    class CatalogHandler(BaseHTTPRequestHandler):
        def respond(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            result = client.request(self.command, self.path, headers=dict(self.headers), content=body)
            content = result.content
            if (result.headers.get("content-type", "").startswith("text/html")
                    and urlsplit(self.path).path == "/jobs"):
                viewport = f"<script>const expectedMobile = {str(width == 375).lower()};</script>"
                content = result.text.replace("</body>", viewport + HARNESS + "</body>").encode()
            self.send_response(result.status_code)
            self.send_header("Content-Type", result.headers["content-type"])
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_POST = respond

    with ThreadingHTTPServer(("127.0.0.1", 0), CatalogHandler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        with TestClient(app, base_url=origin, client=("127.0.0.1", 50000)) as client:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = subprocess.run([
                    chromium, "--headless", "--disable-background-networking", "--disable-component-update",
                    "--no-first-run", "--no-proxy-server", "--no-sandbox", "--disable-gpu",
                    f"--user-data-dir={tmp_path / 'browser'}", f"--window-size={width},844",
                    "--virtual-time-budget=10000", "--dump-dom", origin + "/jobs",
                ], capture_output=True, text=True, encoding="utf-8", timeout=30)
            finally:
                server.shutdown()
                thread.join()

    assert result.returncode == 0, result.stderr
    marker = result.stdout.partition('<pre id="fixture-status"')[2]
    status = marker.partition(">")[2].partition("</pre>")[0]
    assert status == "PASS", status or "Chromium did not return the fixture status"
