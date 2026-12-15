"""Source selection, preview and delivery isolation in the actual browser UI."""
import subprocess

import pytest
from fastapi.testclient import TestClient

from jobfinder import config
from jobfinder.web import app
from tests.test_home_dashboard import chromium as chromium


MOCK = """<script>
const requests = [];
globalThis.fetch = async (url, options) => {
  const data = options?.body ? JSON.parse(options.body) : null;
  requests.push([url,data]);
  if (url === '/api/sources/overview') return Response.json({
    intake:{gmail:{state:'configured'},instagram:{state:'needs_setup'},x:{state:'disabled'}},
    research:{pending:1,recent:[]},boards:[{label:'Workday',group:'Employer boards',count:3,enabled:true}],
    scan:{latest:null},board_count:3
  });
  if (url === '/api/intake/preview') return Response.json({
    token:'temporary',items:[
      {platform:'Instagram',kind:'social',url:'https://www.instagram.com/reel/ABCdef1234/'},
      {platform:'X',kind:'social',url:'https://x.com/i/web/status/123456'}
    ],more:false
  });
  if (url === '/api/intake/save') return Response.json({added:1,skipped:0});
  if (url === '/api/sources/digest') return Response.json({
    whatsapp:'Local summary',email:{eligible:2,review:0},telegram:{eligible:1,review:1},day:'2026-12-10'
  });
  return new Response('',{status:403});
};
</script>"""

VERIFY = """<pre id="fixture-status" hidden>RUNNING</pre><script>
(async () => {
  const select = s => document.querySelector(s);
  const check = (ok,message) => { if (!ok) throw Error(message); };
  const wait = async fn => {
    for (let n=0;n<50;n++) {
      if (fn()) return;
      await new Promise(r=>setTimeout(r,25));
    }
    throw Error('Expected state did not appear');
  };
  const go = async (key) => {
    select('.directory [href="#'+key+'"], .tabs [href="#'+key+'"]').click();
    await wait(()=>select('.directory [href="#'+key+'"][aria-current], .tabs [href="#'+key+'"][aria-current]'));
    check(document.documentElement.scrollWidth<=innerWidth,'layout overflow on '+key);
  };
  await wait(()=>select('#queue-count').textContent==='1');
  await go('x');
  check(select('#setup').hidden && select('#inputs').hidden && select('#preview').disabled,'X inactive');
  check(select('#intake-state').textContent.includes('V2'),'show X deferral');
  await go('instagram');
  check(!select('#setup').hidden, 'unconfigured source missing setup');
  await go('gmail');
  select('#value').value='Fictional';
  select('#value').dispatchEvent(new Event('input',{bubbles:true}));
  check(select('#preview').disabled && requests.length===1,'no provider call before consent');
  select('#consent').click();
  check(!select('#preview').disabled,'consent enables one preview');
  await go('whatsapp');
  select('#value').value='https://x.com/i/web/status/123456';
  select('#value').dispatchEvent(new Event('input',{bubbles:true}));
  select('#preview').click();
  await wait(()=>!select('#results').hidden);
  check(requests[1][1].source==='whatsapp' && !requests[1][1].live,'local preview only');
  select('#choices input').click();
  select('#save').click();
  await wait(()=>select('#feedback a'));
  check(requests[2][1].indices.join(',')==='1' && requests[2][1].token==='temporary','reviewed subset');
  await go('boards');
  check(select('#board-action').getAttribute('href').endsWith('/coverage'),'link to source health');
  check(select('#board-list').textContent.includes('Workday'),'board coverage');
  await go('delivery');
  select('#digest').click();
  await wait(()=>select('#digest-body').textContent.includes('Local summary'));
  check(requests.map(x=>x[0]).join(' ')==='/api/sources/overview /api/intake/preview /api/intake/save /api/sources/overview /api/sources/digest','unexpected request');
  select('#fixture-status').textContent='PASS';
})().catch(err=>document.getElementById('fixture-status').textContent='FAIL '+err.message);
</script>"""


@pytest.mark.parametrize("width", [320, 1366])
def test_sources_in_chromium(chromium, tmp_path, width, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "never-created.db")
    with TestClient(app, base_url="http://localhost") as client:
        page = client.get("/connections").text
    fixture = tmp_path / "sources.html"
    fixture.write_text(page.replace("<body>", "<body>" + MOCK).replace("</body>", VERIFY + "</body>"),
                       encoding="utf-8")
    result = subprocess.run([
        chromium, "--headless", "--disable-background-networking", "--disable-component-update",
        "--no-first-run", "--no-sandbox", "--disable-gpu", f"--user-data-dir={tmp_path / 'profile'}",
        f"--window-size={width},844", "--virtual-time-budget=5000", "--dump-dom", fixture.as_uri(),
    ], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr
    status = result.stdout.partition('<pre id="fixture-status"')[2].partition(">")[2].partition("</pre>")[0]
    assert status == "PASS", status or "Source fixture did not run"
    assert not config.DB_PATH.exists()
