import json
import os
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from jobfinder.web import app


@pytest.fixture
def overview_html():
    response = TestClient(app, base_url="http://127.0.0.1:8765").get("/")
    assert response.status_code == 200
    return response.text


def test_overview_links_and_role_sections_are_available_without_profile_request(overview_html):
    page = overview_html
    navigation = page.split('<nav id="site-nav"')[1].split("</nav>")[0]
    assert 'href="/profile"' in navigation
    assert 'href="/jobs"' in navigation
    assert 'href="/jobs?view=all"' in navigation
    assert 'id="roles"' in page
    assert 'id="imported-openings"' in page
    assert 'data-filter="checked"' not in page


@pytest.fixture(scope="module")
def chromium():
    explicit = os.environ.get("CHROMIUM")
    candidates = [explicit] if explicit else [shutil.which(name) for name in (
        "google-chrome", "chromium", "chromium-browser",
    )]
    for candidate in filter(None, candidates):
        result = subprocess.run([candidate, "--version"], capture_output=True, timeout=5)
        if result.returncode == 0:
            return candidate
    if explicit:
        pytest.fail(f"CHROMIUM could not run: {explicit}")
    pytest.skip("Set CHROMIUM to run the dashboard DOM fixture")


def brief_fixture(case):
    imported = case in {"imported", "returning"}
    returning = case == "returning"
    receipt = {"finished": "2026-12-09T04:00:00Z", "successful": 1, "failures": 1, "scan_state": "partial"}
    return {
        "date": "2026-12-09", "timezone": "Asia/Kolkata",
        "summary": {"priorities": 2 if returning else 0, "apply": int(returning),
                    "verify": int(returning), "newly_observed": int(returning),
                    "checked_openings": int(imported), "followups": int(returning), "research_leads": 0},
        "pipeline": {"prepared": 0, "sent": int(returning), "replies": 0,
                     "interview": 0, "due": int(returning)},
        "scans": {"status": "partial" if returning else "not_run",
                  "latest": receipt if returning else None,
                  "last_success": receipt if returning else None, "stale": not returning},
        "priorities": [
            {"id": 37, "company": "Example Robotics", "title": "Backend Engineer", "location": "Bengaluru",
             "url": "https://example.test/backend", "review_url": "/advisor?job_id=37",
             "freshness": {"first_observed_today": True}, "recommendation": "apply"},
            {"id": 38, "company": "Example Systems", "title": "Systems Engineer", "location": "Remote",
             "url": "https://example.test/systems", "recommendation": "verify",
             "freshness": {"last_observed": "2026-12-03T08:00:00Z"}},
        ] if returning else [],
        "followups": [{"company": "Example Labs", "role": "Platform Engineer", "url": "/tracker?id=8"}]
        if returning else [],
        "private_pack": {"checked_openings": [{
            "company": "Example Ventures", "title": "Imported Platform Engineer", "location": "Pune",
            "url": "https://example.test/platform", "requirements": "Systems experience",
            "freshness": {"last_observed": "2026-12-01T03:00:00Z"},
        }] if imported else []},
    }


HARNESS = """
<pre id="fixture-status" hidden>RUNNING</pre>
<script>
const selector = value => document.querySelector(value);
const content = value => selector(value).textContent.trim();
const check = (label, condition) => { if (!condition) throw new Error(label); };
async function find(assertion, label) {
  for (let attempt = 0; attempt < 40; attempt++) {
    if (assertion()) return;
    await new Promise(resolve => setTimeout(resolve, 25));
  }
  throw new Error(label);
}
function checkMobileWidth() {
  const {clientWidth, scrollWidth} = document.documentElement;
  const viewport = `clientWidth=${clientWidth}, scrollWidth=${scrollWidth}, innerWidth=${innerWidth}`;
  check(`mobile layout breakpoint active (${viewport})`, matchMedia('(max-width: 560px)').matches);
  if (scrollWidth <= clientWidth) return;
  const outside = [...document.body.querySelectorAll('*')].flatMap(element => {
    if (!(element instanceof HTMLElement)) return [];
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height || (rect.left >= 0 && rect.right <= clientWidth)) return [];
    const label = [element.localName, element.id && `#${element.id}`, ...[...element.classList].map(name => `.${name}`)];
    return [`${label.filter(Boolean).join('')} [${rect.left.toFixed(1)}, ${rect.right.toFixed(1)}]`];
  });
  throw new Error(`horizontal overflow (${viewport}). Elements outside viewport: ${outside.slice(0, 8).join(', ') || 'none'}`);
}
async function verify() {
  await find(() => !selector('#scan-button').disabled, 'dashboard initialization');
  checkMobileWidth();
  check('search preferences in navigation', selector('#site-nav [href="/profile"]'));
  for (const url of ['/jobs', '/jobs?view=all']) {
    check(`visible shortcut to ${url}`, selector(`.mobile-discovery [href="${url}"]`).getBoundingClientRect().height > 0);
  }
  check('personalized jobs in the brief', selector('.brief-actions [href="/jobs"]'));
  check('all jobs in the priority section', selector('#roles [href="/jobs?view=all"]'));
  check('no private settings in dashboard', !document.body.innerText.includes('Fictional private name'));
  const title = content('#brief-title');
  if (scenario === 'new') {
    check('setup is first action', title === 'Set up your search' && selector('#brief-link').getAttribute('href') === '/profile');
    check('scan and import are both possible', selector('[data-start-scan]') && selector('#next-list [href="/leads#import-pack"]'));
    check('no phantom jobs', content('#metric-new') === '0' && selector('#imported-openings').hidden);
    check('empty role filters hidden', selector('.role-controls').hidden);
    selector('[data-start-scan]').click();
    await find(() => content('#scan-live').includes('partial coverage'), 'real scan completion feedback');
    check('refreshes coverage', content('#source-state') === 'Partial coverage');
    check('refreshes counts', content('#metric-new') === '1');
    check('scan control resets', !selector('#scan-button').disabled);
  } else if (scenario === 'imported') {
    check('imported evidence surfaced', title === 'Revisit imported openings' && selector('#brief-link').hash === '#imported-openings');
    check('imported evidence ahead of empty shortlist', selector('.role-stack').firstElementChild.id === 'imported-openings');
    check('earlier observation visible', content('#import-list').includes('Snapshot checked'));
    check('snapshots do not inflate discovery counts', content('#metric-new') === '0' && content('#metric-matches') === '0');
    check('snapshots outside discovered roles', !content('#role-list').includes('Imported Platform Engineer'));
  } else if (scenario === 'returning') {
    check('due activity has priority', title === '1 follow-up due' && selector('#brief-link').getAttribute('href') === '/tracker?view=due');
    check('follow-up deep link', selector('#next-list [href="/tracker?id=8#record"]'));
    check('partial coverage visible', content('#source-state') === 'Partial coverage');
    check('discoveries before older snapshots', selector('.role-stack').firstElementChild.id === 'roles');
    check('latest observations and employer link visible', content('#role-list').includes('First seen today') && selector('#role-list [href="https://example.test/backend"]'));
    selector('#eligible-metric').click();
    check('eligible metric applies its filter', selector('[data-filter="apply"]').getAttribute('aria-pressed') === 'true');
    check('filter only affects discovered roles', !content('#role-list').includes('Systems Engineer') && content('#import-list').includes('Imported Platform Engineer'));
    const search = selector('#role-search');
    search.value = 'Missing & not found';
    search.dispatchEvent(new Event('input'));
    check('search fallback opens the matching catalog query',
      selector('.empty-roles a').getAttribute('href') === '/jobs?view=all&q=missing%20%26%20not%20found');
  } else {
    check('missing profile fallback', title === 'Run your first source scan' && !selector('#brief-action').hidden);
    check('optional profile does not block dashboard', selector('#dashboard-error').hidden);
  }
  checkMobileWidth();
}
verify().then(() => { selector('#fixture-status').textContent = 'PASS'; })
  .catch(error => { selector('#fixture-status').textContent = 'FAILED ' + error.message; });
</script>
"""


@pytest.mark.parametrize("case", ["new", "imported", "returning", "profile_unavailable"])
def test_dashboard_in_chromium(chromium, tmp_path, case, overview_html):
    page = overview_html
    data = json.dumps(brief_fixture(case))
    scanned = json.dumps(brief_fixture("returning"))
    mocks = f"""<script>
const scenario = {json.dumps(case)};
let scanned = false;
globalThis.fetch = async path => {{
  if (path === '/api/brief') return Response.json(scanned ? {scanned} : {data});
  if (path === '/api/profile') return scenario === 'profile_unavailable'
    ? new Response('', {{status: 404}})
    : Response.json({{configured: scenario !== 'new', author: 'Fictional private name'}});
  if (path === '/api/find') {{ scanned = true; return Response.json({{ok: true}}); }}
  if (path === '/api/task/find') return Response.json(scanned ? {{state: 'done', new: 1}} : {{state: 'idle'}});
  throw new Error('Unexpected request: ' + path);
}};
</script>"""
    fixture = tmp_path / "dashboard.html"
    fixture.write_text(page.replace("<body>", "<body>" + mocks).replace("</body>", HARNESS + "</body>"),
                       encoding="utf-8")
    result = subprocess.run([
        chromium, "--headless", "--disable-background-networking", "--disable-component-update",
        "--no-first-run", "--no-sandbox", "--disable-gpu", f"--user-data-dir={tmp_path / 'profile'}",
        "--window-size=390,844", "--virtual-time-budget=5000", "--dump-dom", fixture.as_uri(),
    ], capture_output=True, text=True, encoding="utf-8", timeout=25)
    assert result.returncode == 0, result.stderr
    marker = result.stdout.partition('<pre id="fixture-status"')[2]
    status = marker.partition(">")[2].partition("</pre>")[0]
    assert status == "PASS", status or "Chromium did not return the fixture status"
