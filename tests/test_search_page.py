"""Run the search UI offline with the same Chromium fixture as Source health."""
import subprocess
import pytest

from jobfinder.coverage_ui import search_page
from tests.test_home_dashboard import chromium as chromium


_MOCK = """
<script>
history.pushState = (_state, _unused, url) => { window.lastSearch = url; };
window.fetch = async url => {
  if (!url.startsWith('/api/search?')) throw Error("unexpected call");
  const args = new URL(url, 'https://example.org').searchParams;
  const kind = args.get('kind'), offset = Number(args.get('offset'));
  const groups = {all:'All results',jobs:'Jobs',leads:'Unverified leads',pages:'Site text',
    boards:'Employer boards',companies:'Companies',register:'Resource register'};
  const item = {kind:'leads',category:'Unverified lead · Example',name:'Java <img src=x> Engineer',
    note:'Bengaluru',href:'/leads#signals',action:'Research inbox',url:'https://example.org/jobs/1234',
    links:['https://example.org/careers']};
  return {ok:true, json: async () => ({items:kind === 'jobs' ? [] : [item],groups,offset,limit:1,
    count:kind === 'jobs' ? 0 : 2,categories:{all:2,leads:2}})};
};
</script>"""
_VERIFY = """
<pre id="test-status" hidden></pre>
<script>
(async () => {
  const pause = () => new Promise(resolve => setTimeout(resolve, 50));
  const el = selector => document.querySelector('#finder ' + selector);
  const check = (value, why) => { if (!value) throw Error(why); };
  await pause();
  check(el('#results a').href === 'https://example.org/jobs/1234','posting link');
  check(!el('#results img') && el('#results').textContent.includes('<img'),'text encoding');
  el('.suggestions button').click();
  await pause();
  check(window.lastSearch.includes('Java+Bengaluru') && el('#results mark'),'keyword search');
  el('#facets a[href*="kind=leads"]').click();
  await pause();
  check(el('#heading').textContent === 'Unverified leads','filter');
  el('#next').click();
  await pause();
  check(window.lastSearch.includes('offset=1') && el('#next').disabled,'paging');
  check(document.documentElement.scrollWidth <= innerWidth+1,'horizontal overflow');
  el('#facets a[href*="kind=jobs"]').click();
  await pause();
  check(!el('.empty').hidden && el('#warning').hidden,'empty state');
})().then(() => {document.getElementById('test-status').textContent = 'PASS'})
    .catch(e => {document.getElementById('test-status').textContent = 'FAIL ' + e.message});
</script>"""


@pytest.mark.parametrize("width", [390, 1440])
def test_search_in_browser(chromium, tmp_path, width):
    fixture = tmp_path / "search.html"
    page = search_page().replace("<body>", "<body>" + _MOCK).replace("</body>", _VERIFY + "</body>")
    fixture.write_text(page, encoding="utf-8")
    result = subprocess.run([
        chromium, "--headless", "--disable-background-networking", "--disable-component-update",
        "--no-first-run", "--disable-gpu", f"--user-data-dir={tmp_path / 'profile'}",
        f"--window-size={width},844", "--virtual-time-budget=2000", "--dump-dom", fixture.as_uri(),
    ], capture_output=True, text=True, encoding="utf-8", timeout=40,
       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    status = result.stdout.partition('<pre id="test-status"')[2].partition(">")[2].partition("</pre>")[0]
    assert result.returncode == 0 and status == "PASS", status or result.stderr[-400:]
