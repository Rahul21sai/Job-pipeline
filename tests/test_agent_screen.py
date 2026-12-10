"""Exercise the Agent screen with a real browser and an isolated workspace."""
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, store
from jobfinder.discover.base import JobPosting
from jobfinder.web import app
from tests.test_home_dashboard import chromium as chromium


HARNESS = """
<pre id="fixture-status" hidden>RUNNING</pre>
<script>
(() => {
  const select = selector => document.querySelector(selector);
  const check = (condition, label) => { if (!condition) throw new Error(label); };
  async function until(label, predicate) {
    for (let attempt = 0; attempt < 120; attempt++) {
      if (predicate()) return;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    throw new Error(label + ': ' + select('#state-error-message').textContent + ' ' +
      select('#command-error').textContent);
  }
  async function verify() {
    await until('workspace loaded', () => !select('#next-panel').hidden);
    const {clientWidth, scrollWidth} = document.documentElement;
    check(scrollWidth <= clientWidth, 'layout fits viewport');
    check(matchMedia('(max-width: 700px)').matches === expectedMobile, 'expected layout breakpoint');
    const id = new URLSearchParams(location.search).get('job');
    if (!id) {
      check(!select('#current-empty').hidden, 'empty selection');
      select('#job-query').value = 'Example Dynamics';
      select('#job-search').requestSubmit();
      await until('catalog results', () => select('#search-results a'));
      const result = select('#search-results a');
      check(result.textContent.includes('Backend Engineer <em>'), 'posting shown as text');
      result.click();
      return false;
    }
    check(select('#job-autofill').pathname === '/autofill' &&
      new URLSearchParams(select('#job-autofill').search).get('job') === id, 'canonical autofill link');
    select('#next-command').click();
    await until('confirmation required', () => !select('#confirm-command').hidden);
    check(select('#job-facts').textContent.includes('Unsaved'), 'prompt leaves the job unsaved');
    select('#cancel-command').click();
    check(select('#confirm-command').hidden, 'cancel dismisses the prompt');
    select('#next-command').click();
    await until('confirmation shown again', () => !select('#confirm-command').hidden);
    select('#confirm-command').click();
    await until('job saved and recent', () => select('#job-facts').textContent.includes('ShortlistSaved') &&
      select('#recent-jobs a') && select('#next-title').textContent.toLowerCase().includes('draft'));
    const shortlist = Array.from(document.querySelectorAll('#queues li')).find(item =>
      item.querySelector('strong').textContent === 'Shortlist');
    check(shortlist?.querySelector('.queue-count').textContent === '1', 'shortlist count reflects saving');
    const recent = new URL(select('#recent-jobs a').href);
    check(recent.searchParams.get('job') === id, 'recent job resumes canonical context');
    const example = Array.from(document.querySelectorAll('.example')).find(node =>
      node.textContent === 'What should I do next?');
    example.click();
    check(select('#command-text').value === example.textContent, 'example fills command');
    select('#command-form').requestSubmit();
    await until('next command responds', () => !select('#command-result').hidden &&
      /saved master|captured posting/.test(select('#command-result').textContent));
    return true;
  }
  verify().then(done => { if (done) select('#fixture-status').textContent = 'PASS'; })
    .catch(error => { select('#fixture-status').textContent = 'FAILED ' + error.message; });
})();
</script>
"""


@pytest.mark.parametrize("width", [375, 1366])
def test_agent_in_chromium(chromium, tmp_path, monkeypatch, width):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "agent.db")
    posting = JobPosting("lever:fixture", "Example Dynamics", "Backend Engineer <em>", "India",
                         "https://jobs.lever.co/fixture/backend",
                         "Build and maintain Python services and review production incidents.")
    with store.session() as conn:
        store.upsert_job(conn, posting)

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            response = client.request(self.command, self.path, headers=dict(self.headers), content=body)
            content = response.content
            if response.status_code == 200 and urlsplit(self.path).path == "/agent":
                viewport = f"<script>const expectedMobile = {str(width == 375).lower()};</script>"
                content = response.text.replace("</body>", viewport + HARNESS + "</body>").encode()
            self.send_response(response.status_code)
            self.send_header("Content-Type", response.headers["content-type"])
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_POST = respond

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        client = TestClient(app, base_url=origin, client=("127.0.0.1", 50000))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = subprocess.run([
                chromium, "--headless", "--disable-background-networking", "--disable-component-update",
                "--no-first-run", "--no-proxy-server", "--no-sandbox", "--disable-gpu",
                f"--user-data-dir={tmp_path / 'browser'}", f"--window-size={width},844",
                "--virtual-time-budget=12000", "--dump-dom", origin + "/agent",
            ], capture_output=True, text=True, encoding="utf-8", timeout=30)
        finally:
            server.shutdown()
            thread.join()
            client.close()

    assert result.returncode == 0, result.stderr
    marker = result.stdout.partition('<pre id="fixture-status"')[2]
    status = marker.partition(">")[2].partition("</pre>")[0]
    assert status == "PASS", status or "Chromium did not return the fixture status"
    with store.session() as conn:
        assert conn.execute("SELECT count(*) FROM applications").fetchone()[0] == 0
