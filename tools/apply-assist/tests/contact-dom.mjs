import assert from "node:assert/strict";
import {test} from "node:test";
import {readFileSync, mkdtempSync, writeFileSync, rmSync, existsSync} from "node:fs";
import {spawnSync} from "node:child_process";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {pathToFileURL} from "node:url";
import {inspectOrFill, supportedPage} from "../extension/assist.mjs";

const job = "f73a5698-ab17-4ea6-b4c8-87c24b7684a5";
test("only supported top-level hosted application paths are accepted", () => {
  for (const url of [
    "https://job-boards.greenhouse.io/example/jobs/1234#app",
    "https://boards.greenhouse.io/example/jobs/1234?gh_src=sample",
    "https://job-boards.eu.greenhouse.io/example/jobs/9",
    "https://jobs.lever.co/example/" + job + "/apply",
    "https://jobs.eu.lever.co/Example-Labs/" + job + "/apply/",
    "https://jobs.ashbyhq.com/Example/" + job + "/application"
  ]) assert.equal(supportedPage(url),true,url);
  for (const url of [
    "http://job-boards.greenhouse.io/e/jobs/12", "https://jobs.lever.co/example/" + job,
    "https://jobs.ashbyhq.com/account/login", "https://job-boards.greenhouse.io.evil.test/e/jobs/12",
    "https://example.test/greenhouse", "https://job-boards.greenhouse.io:9000/e/jobs/12",
    "https://user@boards.greenhouse.io/e/jobs/12","https://naukri.com/e/jobs/12",
    "https://www.linkedin.com/jobs/view/123", "file:///some/form", undefined
  ]) assert.equal(supportedPage(url),false,String(url));
});
test("extension requests no persistent host, storage or background access", () => {
  const m = JSON.parse(readFileSync(new URL("../extension/manifest.json",import.meta.url)));
  assert.deepEqual(m.permissions,["activeTab","scripting"]);
  for (const k of ["host_permissions","content_scripts","background","externally_connectable","web_accessible_resources"]) assert.equal(m[k],undefined);
  assert.match(m.content_security_policy.extension_pages,/connect-src 'none'/);
});

const chromium = process.env.CHROMIUM || ["/usr/bin/chromium","/usr/bin/chromium-browser","/usr/bin/google-chrome"].find(p => existsSync(p) && spawnSync(p, ["--version"], {timeout:3000}).status === 0);
test("Chromium renders forms, protects existing data and never submits", {skip: !chromium && "Set CHROMIUM to the Chromium executable"}, () => {
  const dir = mkdtempSync(join(tmpdir(), "apply-assist-"));
  const file = join(dir,"fixture.html");
  const fixture = `<!doctype html><html><body>
  <form id="candidate">
    <label>First name *<input id="given"></label>
    <label for="surname">Last name</label><input id="surname" value="Keep">
    <label>Full name<input type="text" id="full"></label>
    <label>Email address<input type="email" id="email"></label>
    <label>Phone number<input type="tel" id="phone"></label>
    <label>Why this company?<input id="essay" autocomplete="given-name"></label>
    <fieldset><legend>Reference details</legend><label>First name<input id="someone"></label></fieldset>
    <label hidden>Email<input id="hidden-email" type="email"></label>
    <label style="opacity:0">First name<input id="invisible"></label>
    <label>First name<input id="locked" readonly></label>
    <fieldset disabled><label>Email<input type="email" id="disabled"></label></fieldset>
    <label>Resume<input type="file" id="upload"></label>
    <label>May we contact you?<input type="checkbox" id="consent"></label>
    <button>Submit</button>
  </form><pre id="test-status">RUNNING</pre>
  <script>
  const $ = id=>document.getElementById(id), fn = ${inspectOrFill.toString()};
  const check=(label,value)=>{if(!value) throw new Error(label)};
  const data={first:"Ada",last:"L",full:"Ada Example",email:"ada@example.test",phone:"123"};
  const summary=$("test-status"); let submit=0, fields=0;
  $("candidate").addEventListener("submit",ev=>{ev.preventDefault();submit++});
  $("candidate").addEventListener("input",()=>fields++);
  try {
    check("reject changed URL", Boolean(fn(location.href+"?changed",data,true).error));
    const preview=fn(location.href,data,false);
    check("preview field",preview.fields.email==="ready");
    check("preview no write",$("email").value==="" && fields===0);
    check("existing name",preview.fields.last==="already filled — unchanged");
    $("given").value="User edited after preview";
    const result=fn(location.href,data,true);
    check("email real event",$("email").value===data.email && fields===3);
    check("preserve existing",$("surname").value==="Keep" && $("given").value==="User edited after preview");
    check("status",result.fields.full==="filled — review on page");
    for(const id of ["essay","someone","hidden-email","invisible","locked","disabled","upload"])
      check("untouched "+id,$(id).value==="");
    check("no consent and no submission",!$("consent").checked && submit===0);
    $("candidate").insertAdjacentHTML("beforeend",'<label>Phone<input type="tel" id="phone2"></label>');
    check("ambiguous",fn(location.href,data,true).fields.phone==="ambiguous — skipped" && $("phone2").value==="");
    const copy=$("candidate").cloneNode(true);document.body.append(copy);
    check("multiple forms",Boolean(fn(location.href,data,true).error));
    copy.remove();$("candidate").hidden=true;check("hidden form",Boolean(fn(location.href,data,true).error));
    summary.textContent="PASS";
  } catch (e){summary.textContent="FAILED "+e.message}
  </script></body></html>`;
  try {
    writeFileSync(file,fixture);
    const r=spawnSync(chromium,["--headless","--disable-gpu","--disable-background-networking","--disable-component-update","--no-first-run","--no-sandbox","--user-data-dir="+join(dir,"profile"),"--dump-dom",pathToFileURL(file).href],{encoding:"utf8", timeout:25000});
    assert.equal(r.status,0,r.error?.message || r.stderr);
    assert.match(r.stdout,/<pre id="test-status">PASS<\/pre>/,r.stdout.match(/<pre id="test-status">([^<]+)/)?.[1]||"Missing fixture status");
  } finally { rmSync(dir,{recursive:true,force:true}); }
});
