"""Exercise the rendered catalog against an isolated local RoleTrail workspace."""
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from fastapi.testclient import TestClient

from jobfinder import catalog, config, store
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
    for (let attempt = 0; attempt < 100; attempt++) {
      if (assertion()) return;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    throw new Error(description + ' (' + location.search + ', ' + summary() + ')');
  }
  function checkMobileWidth(section) {
    const {clientWidth, scrollWidth} = document.documentElement;
    check(clientWidth < 600, 'mobile viewport active');
    check(scrollWidth <= clientWidth, section + ' fits viewport (' + clientWidth + ', ' + scrollWidth + ')');
  }
  async function verify() {
    await until('personalized feed starts with one match', () => settled() && count() === 1);
    check(select('[data-value="for_you"]').getAttribute('aria-pressed') === 'true', 'For you active');
    check(select('#cards h3').textContent.includes('Backend Engineer'), 'expected personalized title');
    checkMobileWidth('personalized feed');

    press('view', 'all');
    await until('broader feed and first page', () => settled() && count() === 24);
    check(parameter('view') === 'all' && summary() === '27 postings', 'all jobs state');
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
    select('#filters-toggle').click();
    check(!select('#extra-filters').hidden && select('#filters-toggle').getAttribute('aria-expanded') === 'true',
      'additional filters expanded');
    choose('work_mode', 'remote');
    await until('incompatible filters show empty state', () => settled() && select('[data-reset]'));
    check(summary() === '0 postings', 'empty result count');
    checkMobileWidth('expanded filters');
    select('[data-reset]').click();
    await until('clear restores first page', () => settled() && count() === 24);
    check(parameter('work_mode') === null && parameter('role_family') === null, 'filters cleared');

    const query = select('#query');
    query.value = 'Backend Python';
    query.dispatchEvent(new Event('input', {bubbles: true}));
    await until('debounced search matches title and requirement', () => settled() && count() === 1);
    check(parameter('q') === query.value, 'search in URL');
    check(select('#cards h3').textContent.includes('<strong data-fixture>'), 'title text remains literal');
    check(!select('#cards [data-fixture]'), 'title markup is escaped');
    select('#cards h3 a').click();
    await until('job details open', () => !select('#detail').hidden && select('#detail h1'));
    check(document.activeElement === select('#detail h1'), 'detail heading focused');
    check(!select('#detail [data-fixture]'), 'detail markup is escaped');
    check(select('#detail h1').textContent.includes('<strong data-fixture>'), 'detail title remains literal');
    check(select('#detail [href^="https://jobs.lever.co/fixture/"]'), 'official posting link');
    check(select('#detail [href^="/workbench?job_id="]'), 'résumé workbench link');
    check(parameter('job') && parameter('q') === 'Backend Python', 'detail keeps search context');
    checkMobileWidth('job details');

    select('#detail [data-bookmark]').click();
    await until('bookmark saved', () => select('#detail [data-bookmark]').getAttribute('aria-pressed') === 'true');
    select('#detail [data-back]').click();
    await until('back link restores searched list', () => !select('#browse').hidden && settled() && count() === 1);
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
  }
  verify().then(() => { select('#fixture-status').textContent = 'PASS'; })
    .catch(error => { select('#fixture-status').textContent = 'FAILED ' + error.message; });
})();
</script>
"""


def test_catalog_in_chromium(chromium, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "catalog.db")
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
            if result.headers.get("content-type", "").startswith("text/html") and self.path == "/jobs":
                content = result.text.replace("</body>", HARNESS + "</body>").encode()
            self.send_response(result.status_code)
            self.send_header("Content-Type", result.headers["content-type"])
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_POST = respond

    with ThreadingHTTPServer(("127.0.0.1", 0), CatalogHandler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        with TestClient(app, base_url=origin) as client:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = subprocess.run([
                    chromium, "--headless", "--disable-background-networking", "--disable-component-update",
                    "--no-first-run", "--no-proxy-server", "--no-sandbox", "--disable-gpu",
                    f"--user-data-dir={tmp_path / 'browser'}", "--window-size=390,844",
                    "--virtual-time-budget=10000", "--dump-dom", origin + "/jobs",
                ], capture_output=True, text=True, encoding="utf-8", timeout=30)
            finally:
                server.shutdown()
                thread.join()

    assert result.returncode == 0, result.stderr
    marker = result.stdout.partition('<pre id="fixture-status"')[2]
    status = marker.partition(">")[2].partition("</pre>")[0]
    assert status == "PASS", status or "Chromium did not return the fixture status"
