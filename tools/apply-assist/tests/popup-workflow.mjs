import assert from "node:assert/strict";
import {test} from "node:test";

const allowed = "https://boards.greenhouse.io/acme/jobs/10";
const another = "https://boards.greenhouse.io/acme/jobs/20";
const local = "http://127.0.0.1:8877/autofill?job=10";
const packet = (changes = {}) => ({
  schema:"roletrail.autofill.v1", target:allowed,
  job:{id:"10", company:"Acme", title:"Analyst"}, expires_at:Date.now() + 60_000,
  values:{first:"Ada",last:"Example",full:"Ada Example",email:"ada@example.test",phone:"",linkedin:"",github:"",portfolio:"",city:""},
  ...changes
});

async function popup(initialUrl, {staged, stored = {}, fields = {first:"ready", email:"ready"}} = {}) {
  const elements = new Map();
  class Element {
    constructor(id){this.id=id;this.value="";this.disabled=id==="fill";this.checked=false;this.hidden=true;this.textContent="";this.events={};this.items=[];}
    addEventListener(k,v){this.events[k]=v}
    replaceChildren(){this.items=[]}
    append(...items){this.items.push(...items)}
    reportValidity(){return true}
  }
  const $=id=>{
    if (!elements.has(id)) elements.set(id,new Element(id));
    return elements.get(id);
  };
  globalThis.document = {getElementById:$, createElement:()=>new Element("")};
  const calls = [], navigation = [], state = {url:initialUrl, during:null};
  globalThis.chrome = {
    tabs:{
      query:async () => [{id:22,url:initialUrl}],
      get:async () => ({id:22,url:state.url}),
      create:async props => {navigation.push(["create",props]); return {id:23};},
      update:async (id, props) => {
        assert.equal(stored["prepared:" + id]?.target, props.url);
        navigation.push(["update",id,props]);
      },
      onUpdated:{addListener:fn => {state.updated = fn;}}
    },
    storage:{session:{
      get:async () => ({...stored}),
      set:async data => Object.assign(stored,data),
      remove:async keys => {for (const key of [keys].flat()) delete stored[key];}
    }},
    scripting:{executeScript:async opts => {
      calls.push(opts);
      if (state.during) state.during();
      if (state.respond) return state.respond(opts);
      return [{documentId:"doc1", result:opts.func.name === "readPacket" ? staged : {fields}}];
    }}
  };
  await import(new URL("../extension/popup.mjs?case="+Math.random(),import.meta.url));
  const select = index => {
    const box = $("results").items[index].items[0].items[0];
    box.checked = !box.checked;
    box.events.change();
  };
  return {$,state,calls,select,navigation,stored};
}

test("unsupported pages receive zero injections",async()=>{
  for (const url of ["https://www.naukri.com/jobs", "https://www.linkedin.com/jobs/view/123",
    "https://tenant.wd5.myworkdayjobs.com/en-US/careers/job/test_123/apply",
    "http://127.0.0.1.example.com/autofill?job=10"]) {
    const p = await popup(url);
    await p.$("preview").events.click();
    await p.$("import").events.click();
    assert.equal(p.$("details").hidden,true);
    assert.equal(p.calls.length,0);
  }
});

test("manual mode fills only individually opted-in values on the reviewed document",async()=>{
  const p = await popup(allowed);
  p.$("first").value = "Example";
  p.$("email").value = "candidate@example.test";
  await p.$("fill").events.click();
  assert.equal(p.calls.length,0);
  await p.$("preview").events.click();
  assert.equal(p.$("fill").disabled,true);
  p.select(1);
  assert.equal(p.$("fill").disabled,false);
  p.select(1);
  assert.equal(p.$("fill").disabled,true);
  p.select(0);
  await p.$("fill").events.click();
  assert.deepEqual(p.calls[0].target,{tabId:22,frameIds:[0]});
  assert.deepEqual(p.calls[1].target,{tabId:22,documentIds:["doc1"]});
  assert.deepEqual(p.calls[1].args,[allowed,{first:"Example"},true,p.calls[0].args[3],null]);
  assert.equal(p.$("fill").disabled,true);
});

test("an edited profile or a navigation invalidates a pending or finished preview",async()=>{
  const p = await popup(allowed);
  p.$("first").value = "Before";
  p.state.during = () => {p.$("first").value="After";p.$("first").events.input();};
  await p.$("preview").events.click();
  assert.equal(p.$("fill").disabled,true);
  await p.$("fill").events.click();
  assert.equal(p.calls.length,1);
  p.state.during = null;
  await p.$("preview").events.click();
  p.select(0);
  p.state.updated(22,{status:"loading"});
  await p.$("fill").events.click();
  assert.equal(p.calls.length,2);
  assert.equal(p.$("results").items.length,0);
});

test("a matching local packet needs explicit import, visible posting review and a second click to open", async () => {
  const p = await popup(local, {staged:JSON.stringify(packet())});
  assert.equal(p.$("source").hidden,false);
  await p.$("open").events.click();
  assert.equal(p.calls.length,0);
  await p.$("import").events.click();
  assert.equal(p.calls[0].func.name,"readPacket");
  assert.equal(p.$("job").textContent,"Analyst · Acme");
  assert.equal(p.$("posting").textContent,allowed);
  assert.deepEqual(p.navigation,[]);
  await p.$("open").events.click();
  assert.deepEqual(p.navigation,[["create",{active:false,url:"about:blank"}],["update",23,{url:allowed,active:true}]]);
  assert.deepEqual(Object.keys(p.stored),["prepared:23"]);
  await p.$("forget").events.click();
});

test("wrong, expired, malicious and malformed staged packets never open a destination", async () => {
  for (const staged of [JSON.stringify(packet({job:{id:"20",company:"Acme",title:"Analyst"}})),
    JSON.stringify(packet({target:"https://boards.greenhouse.io.bad.test/acme/jobs/10"})),
    JSON.stringify(packet({expires_at:Date.now()-1})), "{malformed"]) {
    const p = await popup(local,{staged});
    await p.$("import").events.click();
    assert.equal(p.$("open").hidden,true);
    await p.$("open").events.click();
    assert.deepEqual(p.navigation,[]);
  }
});

test("prepared values are bound to a tab and exact posting and can be forgotten", async () => {
  const wrong = await popup(another,{stored:{"prepared:22":packet()}});
  assert.equal(wrong.$("first").value,"");
  assert.deepEqual(wrong.stored,{});
  const other = await popup(allowed,{stored:{"prepared:23":packet()}});
  assert.equal(other.$("first").value,"");
  const p = await popup(allowed,{stored:{"prepared:22":packet()}});
  assert.equal(p.$("first").value,"Ada");
  assert.equal(p.$("first").readOnly,true);
  assert.equal(p.calls.length,0);
  await p.$("preview").events.click();
  p.select(1);
  await p.$("fill").events.click();
  assert.deepEqual(p.calls[1].args[1],{email:"ada@example.test"});
  assert.equal(p.calls[1].args[4],p.stored["prepared:22"].expires_at);
  await p.$("forget").events.click();
  assert.equal(p.$("first").value,"");
  assert.equal(p.$("first").readOnly,false);
  assert.deepEqual(p.stored,{});
});

test("prepared details that expire after selection cannot be injected", async () => {
  const current = packet();
  const p = await popup(allowed,{stored:{"prepared:22":current}});
  await p.$("preview").events.click();
  p.select(0);
  const originalNow = Date.now;
  Date.now = () => current.expires_at;
  try {
    await p.$("fill").events.click();
    assert.equal(p.calls.length,1);
    assert.deepEqual(p.stored,{});
    assert.equal(p.$("results").items.length,0);
  } finally {
    Date.now = originalNow;
  }
});

test("capturing a public posting is separate from application preview and filling", async () => {
  const p = await popup(allowed + "?gh_src=test");
  assert.equal(p.calls.length,0);
  await p.$("read-job").events.click();
  assert.equal(p.calls.length,1);
  assert.equal(p.calls[0].func.name,"readJob");
  assert.equal(p.$("capture-url").value,allowed);
  assert.match(p.$("capture-status").textContent,/manually/);
  p.$("capture-title").value="Engineer";
  p.$("capture-requirements").value="Java";
  p.$("capture-url").value=another;
  p.$("capture-url").events.input();
  assert.equal(p.$("capture-title").value,"");
  assert.equal(p.$("capture-requirements").value,"");
  assert.equal(p.$("capture-url").value,another);
  assert.equal(p.$("fill").disabled,true);
  assert.deepEqual(p.stored,{});
  assert.deepEqual(p.navigation,[]);
  const other = await popup("https://www.linkedin.com/jobs/view/123456");
  await other.$("read-job").events.click();
  assert.equal(other.calls.length,0);
});

test("reviewed one-off corrections require a fresh preview and leave the profile unchanged", async () => {
  const p = await popup(allowed,{stored:{"prepared:22":packet()}});
  await p.$("preview").events.click();
  const row = p.$("results").items[1];
  assert.match(row.items[1].textContent,/Saved contact profile/);
  p.select(1);
  const email = p.$("email");
  email.focus = () => {};
  row.items[2].events.click();
  assert.equal(email.readOnly,false);
  assert.equal(p.$("fill").disabled,true);
  email.value="corrected@example.test";
  email.events.input();
  await p.$("preview").events.click();
  assert.match(p.$("results").items[1].items[1].textContent,/Edited here/);
  p.select(1);
  await p.$("fill").events.click();
  assert.deepEqual(p.calls[2].args[1],{email:"corrected@example.test"});
  assert.equal(p.stored["prepared:22"].values.email,"ada@example.test");
  await p.$("forget").events.click();
});

const lever = "https://jobs.lever.co/example/f73a5698-ab17-4ea6-b4c8-87c24b7684a5/apply";
const portal = {version_id:1,pdf_sha256:"a".repeat(64)};
const fingerprint = "b".repeat(64);
const armed = () => packet({target:lever,portal,source:{url:local,tabId:12,documentId:"local-document"}});

function simulateForm(p, reserved = true) {
  p.state.respond = ({func, args, target}) => {
    if (func.name === "reservePortal") {
      assert.deepEqual(target,{tabId:12,documentIds:["local-document"]});
      assert.equal(args[0],local);
      assert.deepEqual(args[1],{
        job:"10",target:lever, ...portal, form_sha256:fingerprint, expires_at:p.stored["prepared:22"].expires_at
      });
      return [{documentId:"local-document",result:reserved}];
    }
    assert.equal(func.name,"portalForm");
    const phase = args[2];
    if (phase !== "review") {
      assert.deepEqual(target,{tabId:22,documentIds:["employer"]});
      assert.equal(args[1],p.calls[0].args[1]);
      assert.equal(args[3],fingerprint);
    }
    const result = {review:{digest:fingerprint, rows:[["Email","ada@example.test"]],expires:Date.now()+40_000},
      verify:{ready:true}, submit:{attempted:true}};
    return [{documentId:"employer", result:result[phase]}];
  };
}

test("only an armed packet can open a one-time submission review", async () => {
  for (const data of [packet({target:lever}), {...armed(),source:undefined},
    {...armed(),source:{tabId:3,url:"https://example.test",documentId:"local"}}]) {
    const p = await popup(lever,{stored:{"prepared:22":data}});
    assert.equal(p.$("portal").hidden,true);
    await p.$("portal-preview").events.click();
    assert.equal(p.calls.length,0);
    await p.$("forget").events.click();
  }
  const source = await popup(local,{staged:JSON.stringify(armed())});
  await source.$("import").events.click();
  assert.equal(source.$("portal").hidden,true);
  await source.$("open").events.click();
  assert.deepEqual(source.stored["prepared:23"].source,{tabId:22,documentId:"doc1",url:local});
  await source.$("forget").events.click();
});

test("an approved review reserves once on the original document and submits once on the employer tab", async () => {
  const p = await popup(lever,{stored:{"prepared:22":armed()}});
  assert.equal(p.$("portal").hidden,false);
  simulateForm(p);
  await p.$("portal-preview").events.click();
  assert.equal(p.$("portal-fields").items[1].textContent,"ada@example.test");
  assert.equal(p.$("portal-url").textContent,lever);
  await p.$("portal-submit").events.click();
  assert.equal(p.calls.length,1);
  p.$("portal-check").checked = true;
  p.$("portal-check").events.change();
  await Promise.all([p.$("portal-submit").events.click(),p.$("portal-submit").events.click()]);
  await p.$("portal-submit").events.click();
  assert.deepEqual(p.calls.map(c => c.args[2] || c.func.name),["review","verify","reservePortal","submit"]);
  assert.deepEqual(p.stored,{});
  assert.match(p.$("summary").textContent,/Check the employer/);
  assert.equal(p.$("portal-url").textContent,"");
  assert.deepEqual(p.$("portal-fields").items,[]);
});

test("a refused reservation or an edited review cannot reach Submit", async () => {
  const p = await popup(lever,{stored:{"prepared:22":armed()}});
  simulateForm(p,false);
  await p.$("portal-preview").events.click();
  p.$("portal-check").checked = true;
  p.$("portal-check").events.change();
  p.$("first").events.input();
  await p.$("portal-submit").events.click();
  assert.equal(p.calls.length,1);
  assert.equal(p.$("portal-check").checked,false);
  p.calls.length = 0;
  await p.$("portal-preview").events.click();
  p.$("portal-check").checked = true;
  p.$("portal-check").events.change();
  await p.$("portal-submit").events.click();
  assert.deepEqual(p.calls.map(c => c.args[2] || c.func.name),["review","verify","reservePortal"]);
  assert.match(p.$("summary").textContent,/before retrying/);
  assert.deepEqual(p.stored,{});
});
