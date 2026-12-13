import assert from "node:assert/strict";
import {test} from "node:test";
import {readFileSync, mkdtempSync, writeFileSync, rmSync, existsSync} from "node:fs";
import {spawnSync} from "node:child_process";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {pathToFileURL} from "node:url";
import {captureTarget, inspectOrFill, readJob, supportedPage} from "../extension/assist.mjs";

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
test("extension requests no persistent host or background access", () => {
  const m = JSON.parse(readFileSync(new URL("../extension/manifest.json",import.meta.url)));
  assert.deepEqual(m.permissions,["activeTab","scripting","storage"]);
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
    <label>Full name<span class="required">✱</span><input type="text" id="full" name="name"></label>
    <label>Email<span class="required">✱</span><input type="email" id="email" name="email"></label>
    <label>Phone<input type="text" id="phone" name="phone"></label>
    <label>LinkedIn URL<input type="text" id="linkedin" name="urls[LinkedIn]"></label>
    <label>GitHub URL<input type="text" id="github" name="urls[GitHub]"></label>
    <label>Portfolio URL<input type="text" id="portfolio" name="urls[Portfolio]"></label>
    <label>Current city<input id="city" autocomplete="address-level2"></label>
    <label>City<input id="preferred-city" role="combobox" aria-autocomplete="list"></label>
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
    const profile = {linkedin:"https://www.linkedin.com/in/ada", github:"https://github.com/ada",
      portfolio:"https://ada.example", city:"London"};
    const ready = fn(location.href, profile, false, "review-1");
    check("profile fields ready", Object.keys(profile).every(key => ready.fields[key] === "ready"));
    check("no profile mutation before opt-in", Object.keys(profile).every(key => $(key).value === ""));
    const oldCity = $("city");
    oldCity.replaceWith(oldCity.cloneNode());
    const selected = fn(location.href, {linkedin:profile.linkedin, city:profile.city}, true, "review-1");
    check("fill opted-in profile", $("linkedin").value === profile.linkedin);
    check("do not fill moved field", selected.fields.city === "field changed — preview again" && $("city").value === "");
    check("do not fill unreviewed profile", $("github").value === "" && $("portfolio").value === "" && $("preferred-city").value === "");
    check("review token cannot be reused", Boolean(fn(location.href, {city:profile.city}, true, "review-1").error));
    const invalid = fn(location.href, {portfolio:"javascript:alert(0)"}, false, "review-2");
    check("invalid portfolio rejected", invalid.fields.portfolio === "enter a profile or portfolio URL");
    check("expired packet cannot fill", Boolean(fn(location.href, profile, true, "review-2", Date.now()-1).error));
    fn(location.href, profile, false, "review-3");
    fn(location.href, {github:profile.github}, true, "review-3");
    check("GitHub filled", $("github").value === profile.github);
    check("idempotency", fn(location.href, profile, false, "review-4").fields.github === "already filled — unchanged");
    check("no submission or attachments after profile fill", submit === 0 && $("upload").value === "" && !$("consent").checked);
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

test("capture accepts a narrow set of posting routes and omits private query data", () => {
  const green = "https://boards.greenhouse.io/fern/jobs/1234";
  assert.deepEqual(captureTarget(green+"?token=secret#details"), {url:green, id:"1234"});
  for (const url of ["https://jobs.lever.co/company/"+job, "https://jobs.ashbyhq.com/company/"+job,
    "https://employer.wd5.myworkdayjobs.com/careers/job/city/Title_R123", "https://www.amazon.jobs/en/jobs/12345/role"]) {
    assert.equal(captureTarget(url)?.url,url);
  }
  for (const url of ["https://jobs.lever.co/company/"+job+"/apply", "https://jobs.ashbyhq.com/company/"+job+"/application",
    "https://employer.wd5.myworkdayjobs.com/careers/job/city/Title_R123_US",
    "https://employer.wd5.myworkdayjobs.com/careers/job/city/Title_1",
    "https://boards.greenhouse.io/a..b/jobs/122",
    green.replace(".io", ".io.other.test"), "https://localhost/jobs/1234", "https://www.linkedin.com/jobs/view/1234",
    "https://jobs.ashbyhq.com/company/", "https://boards.greenhouse.io/fern/jobs/"]) {
    assert.equal(captureTarget(url),null);
  }
});

test("posting capture reads visible job content only", {skip: !chromium && "Set CHROMIUM to the Chromium executable"}, () => {
  const dir = mkdtempSync(join(tmpdir(),"capture-job-"));
  try {
    const file = join(dir,"fixture.html");
    writeFileSync(file,`<!doctype html><html><body><main><h1>Backend Engineer</h1>
      <p class="company-name">Test Corp</p><div class="location">Bengaluru</div>
      <div id="content">Required <strong>Java</strong>
        <form>private<input value="private"><textarea>private</textarea></form>
        <div hidden>private</div><div aria-hidden="true">private</div><div contenteditable>private</div>
        <span style="display:none">private</span><div role="textbox">private</div>
      </div></main><output id="result"></output>
      <script>
        const read = (${readJob.toString()});
        const result = read(location.href);
        if (JSON.stringify(result) === JSON.stringify({title:"Backend Engineer",company:"Test Corp",location:"Bengaluru",requirements:"Required Java"})
            && read(location.href+"#changed")===null) {
          document.body.insertAdjacentHTML("afterbegin",'<input type="password">');
          if (read(location.href)===null) document.querySelector("output").textContent="PASS";
        }
      </script></body></html>`);
    const run = spawnSync(chromium, ["--headless", "--disable-gpu", "--disable-background-networking",
      "--no-first-run", "--no-sandbox", "--user-data-dir="+join(dir,"profile"), "--dump-dom", pathToFileURL(file).href],
      {encoding:"utf8",timeout:25000});
    assert.equal(run.status,0,run.error?.message || run.stderr);
    assert.match(run.stdout,/<output id="result">PASS<\/output>/);
  } finally { rmSync(dir,{recursive:true,force:true}); }
});
