"""Offline source-health fixture. All provider responses are synthetic."""

import subprocess

import pytest

from jobfinder.coverage_ui import page
from tests.test_home_dashboard import chromium as chromium


def test_local_page_links():
    html = page()
    assert 'href="/coverage" aria-current="page"' in html
    assert 'href="/resources"' in html and 'href="/jobs?view=all"' in html
    assert "/* STYLE */" not in html and "/* SCRIPT */" not in html


_MOCK = """
<script>
const checked_at = '2020-01-01T12:00:00Z';
const targets = ['jobs','failed','partial','unchecked','unsupported','empty'].map((state, i) => ({
  state, provider:'sample', id:'sample:' + i, company:i ? 'Sample ' + i : '<b>Example & Co</b>',
  jobs:[5,0,2,0,0,0][i], india:i ? 0 : 1, checked_at:i === 3 ? null : checked_at, original:i < 2,
  detail:i === 1 ? '<img src=x>' + 'a'.repeat(80) : ''
}));
let reads = 0, starts = 0;
globalThis.fetch = async (url, options = {}) => {
  if (url !== '/api/coverage') throw Error('unexpected request');
  if (options.method === 'POST') {
    if (options.headers?.['X-RoleTrail'] !== 'local') throw Error('missing local action header');
    starts++;
    return Response.json({running:true}, {status:202});
  }
  if (++reads === 1) return new Response('', {status:503});
  return Response.json({
    targets, feeds:[{...targets[0], company:'Sample feed'}], ingested:false, unique:7, new:0,
    interval_minutes:60, next_run_at:checked_at, finished_at:checked_at, running:reads === 3,
    workers:{supervisor:true, collector:false, monitor:true},
    page_checks:{total:1, interval_minutes:60, verification:{state:'checking'}}
  });
};
</script>
"""


_VERIFY = """
<pre id="status" hidden></pre>
<script>
const find = selector => document.querySelector(selector);
const check = (value, label) => { if (!value) throw Error(label); };
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
async function verify() {
  await wait(50);
  check(find('#problem').textContent.includes('Could not load'), 'read error');
  find('#retry').click();
  await wait(50);
  check(starts === 0 && reads === 2, 'never scan on read');
  check(find('#summary').textContent.includes('2 of 6 boards returned jobs'), 'counts include partial jobs');
  check(find('#checked').textContent.includes('Over 24 hours') && find('#checked').textContent.includes('Next due')
    && find('#checked a').getAttribute('href') === '/collection',
    'freshness and schedule');
  check(find('#checked').textContent.includes('Check overdue') &&
    find('#checked').textContent.includes('collector'), 'overdue and missing workers');
  check(find('#verified-jobs').textContent === 'Checking posting details', 'no invented zero count');
  check(find('#feed-list').textContent.includes('Sample feed'), 'separate feeds');
  check(find('#ingestion').textContent.includes('no jobs imported'), 'audit only');
  check(!find('tbody b') && !find('tbody img'), 'safe rendering');
  check(find('tbody a').getAttribute('href').includes('%26'), 'encoded search link');
  check(document.documentElement.scrollWidth <= document.documentElement.clientWidth, 'horizontal overflow');
  find('#original').click();
  check(find('#summary').textContent.includes('1 of 2 boards returned jobs') &&
    find('#shown').textContent === '2 of 2 boards' && find('[data-state=partial] span').textContent === '0',
    'pilot scope recounts outcomes');
  find('#reset').click();
  find('[data-state=failed]').click();
  check(find('#shown').textContent === '1 of 6 boards', 'filter failed boards');
  check(find('.count').textContent === '—', 'failed is unknown');
  find('[data-state=empty]').click();
  check(find('.count').textContent === '0', 'empty is confirmed zero');
  find('#india').click();
  check(find('.empty-result'), 'empty filter combination');
  find('#reset').click();
  find('#query').value = 'ample 4';
  find('#query').dispatchEvent(new Event('input'));
  await wait(220);
  check(find('tbody .unsupported'), 'search provider');
  find('#check').click();
  await wait(50);
  check(starts === 1 && find('#check').disabled, 'manual scan only');
  check(find('tbody .unsupported'), 'filter survives reload');
}
verify().then(() => { find('#status').textContent = 'PASS'; })
  .catch(error => { find('#status').textContent = 'FAILED ' + error.message; });
</script>
"""


@pytest.mark.parametrize("width", [320, 390, 820, 1440])
def test_source_health_fixture(chromium, tmp_path, width):
    html = page().replace("<body>", "<body>" + _MOCK).replace("</body>", _VERIFY + "</body>")
    fixture = tmp_path / "coverage.html"
    fixture.write_text(html, encoding="utf-8")
    result = subprocess.run([
        chromium, "--headless", "--disable-background-networking", "--disable-component-update",
        "--no-first-run", "--no-sandbox", "--disable-gpu", f"--user-data-dir={tmp_path / 'profile'}",
        f"--window-size={width},844", "--virtual-time-budget=2000", "--dump-dom", fixture.as_uri(),
    ], capture_output=True, text=True, encoding="utf-8", timeout=25)
    assert result.returncode == 0, result.stderr
    status = result.stdout.partition('<pre id="status"')[2].partition(">")[2].partition("</pre>")[0]
    assert status == "PASS", status or "Missing fixture result"
