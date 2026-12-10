"""Account settings accept private inputs only after an explicit local action."""

import subprocess
from html.parser import HTMLParser

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobfinder.setup_web import router
from tests.test_home_dashboard import chromium as chromium


def page_response():
    app = FastAPI()
    app.include_router(router)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        return client.get("/settings/connections")


class PageControls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def test_settings_page_is_local_and_no_store(monkeypatch):
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", "fictional-secret-do-not-expose")
    response = page_response()
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "fictional-secret-do-not-expose" not in response.text
    assert "/* SETUP_SCRIPT */" not in response.text
    parser = PageControls()
    parser.feed(response.text)
    assert any(tag == "aside" and attrs.get("data-screen") == "setup" for tag, attrs in parser.tags)
    assert all("src" not in attrs for tag, attrs in parser.tags if tag == "script")
    form, = [attrs for tag, attrs in parser.tags if tag == "form"]
    assert form["autocomplete"] == "off" and form["method"] == "post"
    assert all("value" not in attrs for tag, attrs in parser.tags if tag == "input")


# These responses impersonate local API metadata. None of the credentials or identities are real.
MOCK = """<script>
const requests = [];
const record = (id,label,fields) => ({id,label,fields,oauth:id==='gmail',configured:false,
  managed:false,verification:'untested',checked_at:null,check_description:'Read fictional metadata.'});
const fields = (name,label,secret) => ({name,label,secret,optional:false,options:[]});
const sample = {
  gmail:record('gmail','Gmail label intake', [fields('client_id','Desktop app ID',false),
    fields('client_secret','Desktop app secret',true)]),
  x:record('x','X recent search',[fields('token','App bearer token',true)]),
  notion:record('notion','Notion tracker',[fields('token','Integration token',true)]),
  email:record('email','Email digest',[fields('password','SMTP password',true)]),
};
sample.notion.configured = true;
Object.assign(sample.email,{configured:true,verify_supported:false,check_description:'Custom SMTP host.'});
let verified = false;
let rejectOnce = true;
globalThis.fetch = async (url, options={}) => {
  requests.push({url,method:options.method || 'GET',headers:options.headers || {}});
  if (!options.method) return Response.json({connectors:Object.values(sample)});
  const [, , , id, action] = url.split('/');
  const data = JSON.parse(options.body);
  if (options.headers['X-RoleTrail']!=='local' || options.headers['Content-Type']!=='application/json') {
    return new Response('',{status:403});
  }
  if (id==='gmail' && action==='authorize') {
    return Response.json({authorization_url:'https://example.invalid/'});
  }
  if (id !== 'x') return new Response('',{status:404});
  if (action==='save') {
    if (data.fields.token!=='fictional-access-token') return new Response('',{status:422});
    if (rejectOnce) {rejectOnce=false; return Response.json({detail:'Check the field “App bearer token”.'},{status:422});}
    Object.assign(sample.x,{managed:true,configured:true,verification:'untested'});
  }
  if (action==='verify') {
    Object.assign(sample.x,{verification:verified?'verified':'failed',checked_at:'2026-01-01T09:00:00Z'});
    verified=true;
  }
  if (action==='clear') {
    Object.assign(sample.x,{managed:false,configured:false,verification:'untested',checked_at:null});
  }
  return Response.json(sample.x);
};
</script>"""

VERIFY = """<pre id="test-result">RUNNING</pre><script>
(async()=>{
 const get=id=>document.getElementById(id);
 const assert=(ok,msg)=>{ if(!ok) throw Error(msg); };
 const wait=async fn=>{for(let n=0;n<80;n++) {if(fn()) return; await new Promise(r=>setTimeout(r,20));}
   throw Error('Timeout waiting for expected screen');};
 const go=async id=>{document.querySelector('#provider-list a[href="#'+id+'"]').click();
   await wait(()=>get('provider-title').textContent===sample[id].label);};
 await wait(()=>!get('setup-layout').hidden);
 await go('x');
 assert(requests.length===1 && requests[0].method==='GET','opening and selecting must only read local status');
 const credential=()=>get('account-field-token');
 assert(credential().type==='password' && credential().value==='', 'never prefill a secret');
 credential().value='fictional-access-token';
 get('save').click();
 await wait(()=>get('action-result').textContent.includes('bearer token field'));
 assert(credential().value==='fictional-access-token','correctable field must stay editable');
 get('save').click();
 await wait(()=>get('provider-state').textContent==='Ready to check');
 assert(!credential(),'secret must be removed from the page after saving');
 assert(get('use-connection').getAttribute('href')==='/connections#x','route back to configured source');
 assert(requests.filter(r=>r.url.endsWith('/verify')).length===0,'saving must not attempt access');
 get('verify').click(); await wait(()=>get('provider-state').textContent==='Check failed');
 get('verify').click(); await wait(()=>get('provider-state').textContent==='Access verified');
 get('edit').click();
 assert(credential().value==='','no secret returned for editing');
 credential().value='discard-on-cancel'; get('cancel').click();
 get('edit').click(); assert(credential().value==='','cancel discards edits'); get('cancel').click();
 get('forget').click(); get('cancel-forget').click();
 assert(requests.filter(r=>r.url.endsWith('/clear')).length===0, 'cancel must keep the account');
 get('forget').click(); get('confirm-forget').click();
 await wait(()=>get('provider-state').textContent==='Needs setup');
 assert(credential().value==='' && get('check-section').hidden,'unconfigured after removal');
 await go('notion');
 assert(get('remove-section').hidden && get('account-location').textContent.includes('environment'),
   'environment settings cannot be forgotten from the app');
 await go('email');
 assert(get('verify').hidden && get('check-description').textContent.includes('Custom SMTP'),
   'a configured custom SMTP account should explain how to check it');
 await go('gmail');
 get('account-field-client_id').value='fictional-client';
 get('account-field-client_secret').value='fictional-app-secret';
 get('save').click();
 await wait(()=>get('action-result').textContent.includes('authorization could not start'));
 assert(requests.some(r=>r.url.endsWith('/gmail/authorize')),'Google authorization must use separate entry');
 assert(document.documentElement.scrollWidth<=innerWidth,'page overflows');
 get('test-result').textContent='PASS';
})().catch(e=>document.getElementById('test-result').textContent='FAIL '+e.message);
</script>"""


@pytest.mark.parametrize("width", [320, 1366])
def test_account_setup_in_browser(chromium, tmp_path, width):
    page = page_response().text.replace("<body>", "<body>" + MOCK).replace("</body>", VERIFY + "</body>")
    fixture = tmp_path / "accounts.html"
    fixture.write_text(page, encoding="utf-8")
    result = subprocess.run([
        chromium, "--headless", "--disable-background-networking", "--disable-component-update",
        "--no-first-run", "--no-sandbox", "--disable-gpu", f"--user-data-dir={tmp_path / 'profile'}",
        f"--window-size={width},844", "--virtual-time-budget=6000", "--dump-dom", fixture.as_uri(),
    ], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr
    status = result.stdout.partition('<pre id="test-result">')[2].partition("</pre>")[0]
    assert status == "PASS", status or "Account setup browser fixture did not run"
