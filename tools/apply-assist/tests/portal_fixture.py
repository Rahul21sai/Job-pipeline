"""Run injected extension functions in real Chromium with all traffic intercepted."""
import hashlib
import json
import sys
import time

from playwright.sync_api import sync_playwright

POSTING = "https://jobs.lever.co/example/f73a5698-ab17-4ea6-b4c8-87c24b7684a5/apply"
LOCAL = "http://127.0.0.1:8765/autofill?job=sample"
RESERVE = "http://127.0.0.1:8765/api/autofill/portal-reserve"
FILE = b"%PDF-1.4\n%RoleTrail synthetic fixture"
PACKET = {
    "target": POSTING, "job": {"id": "sample"},
    "schema": "roletrail.autofill.v1", "expires_at": int(time.time() * 1000) + 600_000,
    "portal": {"version_id": 3, "pdf_sha256": hashlib.sha256(FILE).hexdigest()},
}
BINDING = {**PACKET["portal"], "target": POSTING, "expires_at": PACKET["expires_at"]}
FORM = """<!doctype html><meta charset="utf-8"><title>Example</title>
<form method="post" enctype="multipart/form-data">
  <input type="hidden" name="tracking" value="hidden-value">
  <label>Full name<input name="name" required value="Ada Example"></label>
  <label>Email<input type="email" name="email" required value="ada@example.test"></label>
  <label>Resume<input type="file" name="resume" required></label>
  <div class="application-question custom-question">
    <div class="application-label">Why apply? ✱</div>
    <textarea name="motivation" required>Work on API design</textarea>
  </div>
  <label>Consent<input type="checkbox" required name="terms" checked></label>
  <button type="submit">Submit application</button>
</form>"""
scripts = json.load(sys.stdin)
requests = []
posts = []


def intercept(route):
    request = route.request
    if request.url == LOCAL and request.method == "GET":
        source = '<script type="application/json" id="roletrail-autofill-packet">'
        route.fulfill(content_type="text/html", body=source + json.dumps(PACKET) + "</script>")
    elif request.url == RESERVE and request.method == "POST":
        requests.append(request.post_data_json)
        route.fulfill(json={"reserved": len(requests) == 1})
    elif request.url == POSTING and request.method == "GET":
        route.fulfill(content_type="text/html", body=FORM)
    elif request.url == POSTING and request.method == "POST":
        posts.append(request.headers["content-type"])
        route.fulfill(status=204)
    else:
        route.abort()


with sync_playwright() as driver:
    browser = driver.chromium.launch(
        executable_path=sys.argv[1], args=[
            "--no-sandbox", "--disable-gpu", "--disable-background-networking",
            "--host-resolver-rules=MAP * ~NOTFOUND",
        ])
    context = browser.new_context(offline=True, service_workers="block")
    context.route("**/*", intercept)
    page = context.new_page()
    source = context.new_page()
    source.goto(LOCAL)

    def load():
        page.goto(POSTING)
        page.locator('[name=resume]').set_input_files(
            {"name": "resume.pdf", "mimeType": "application/pdf", "buffer": FILE})

    def form(phase="review", digest="", binding=BINDING):
        return page.evaluate("args => (" + scripts["portal"] + ")(...args)",
                             [binding, "review-token", phase, digest])

    def reserve(data):
        return source.evaluate("args => (" + scripts["reserve"] + ")(...args)", [LOCAL, data])

    for script in [
        "document.querySelector('textarea').value=''",
        "document.querySelector('[name=terms]').checked=false",
        "document.querySelector('form').noValidate=true",
        "document.querySelector('form').method='GET'",
        "document.querySelector('button').formNoValidate=true",
        "document.querySelector('button').disabled=true",
        "document.querySelector('button').type='button'",
        "document.querySelector('button').formAction='https://example.test/other'",
        "document.querySelector('form').action='https://example.test/other'",
        "document.querySelector('form').target='_blank'",
        "document.body.insertAdjacentHTML('beforeend','<div class=g-recaptcha></div>')",
        "document.querySelector('form').insertAdjacentHTML('beforeend','<input type=password>')",
        "document.querySelector('form').insertAdjacentHTML('beforeend','<button>Other</button>')",
        "document.body.append(document.querySelector('form').cloneNode(true))",
    ]:
        load()
        page.evaluate(script)
        assert "error" in form(), script
    # A public Lever variant had a scripted button and hCaptcha. Contact
    # assistance is still available, but that form must never auto-submit.
    load()
    page.evaluate("""() => {
      document.querySelector('button').type = 'button';
      document.querySelector('button').id = 'btn-submit';
      document.querySelector('[name=name]').value = '';
      document.querySelector('[name=email]').value = '';
      const challenge = document.createElement('iframe');
      challenge.title = 'Widget containing checkbox for hCaptcha security challenge';
      document.querySelector('form').append(challenge);
    }""")
    for write in [False, True]:
        contact = page.evaluate("args => (" + scripts["contact"] + ")(...args)",
                                [POSTING, {"full": "Ada Example", "email": "ada@example.test"}, write, "token"])
        for name in ["full", "email"]:
            assert contact["fields"][name].startswith("filled" if write else "ready")
    assert "verification" in form()["error"]
    load()
    assert "error" in form(binding={**BINDING, "target": POSTING + "?changed"})
    assert "error" in form(binding={**BINDING, "expires_at": 123})
    assert "error" in form(binding={**BINDING, "pdf_sha256": "0" * 64})
    assert "error" in form("submit")
    for change in [
        "document.querySelector('textarea').value = 'changed'",
        "document.querySelector('[type=hidden]').value = 'changed'",
        "document.querySelector('button').replaceWith(document.querySelector('button').cloneNode(true))",
    ]:
        load()
        snapshot = form()
        assert "digest" in snapshot, snapshot
        assert "hidden-value" not in json.dumps(snapshot)
        assert ["Why apply? ✱", "Work on API design"] in snapshot["rows"]
        assert "resume.pdf" in json.dumps(snapshot) and "API design" in json.dumps(snapshot)
        page.evaluate(change)
        assert "error" in form("submit", snapshot["digest"]), change
    assert not posts and not requests
    load()
    preview = form()
    review_hash = preview["digest"]
    assert form("verify", review_hash) == {"ready": True}
    reservation = {**BINDING, "job": "sample", "form_sha256": review_hash}
    assert not reserve({**reservation, "job": "another"}) and not requests
    assert reserve(reservation) and requests == [reservation]
    assert not posts
    with page.expect_request(lambda req: req.url == POSTING and req.method == "POST", timeout=5000):
        assert form("submit", review_hash) == {"attempted": True}
    assert "error" in form("submit", review_hash)
    assert "error" in form()
    assert not reserve(reservation)
    assert len(posts) == 1 and posts[0].startswith("multipart/form-data"), posts
    print("one intercepted POST")
    browser.close()
