import assert from "node:assert/strict";
import {test} from "node:test";
import vm from "node:vm";
import {localJob, readPacket, validatePacket} from "../extension/packet.mjs";

const now = 1_800_000_000_000;
const uuid = "f73a5698-ab17-4ea6-b4c8-87c24b7684a5";
const packet = {
  schema:"roletrail.autofill.v1",
  target:"https://jobs.ashbyhq.com/company/" + uuid + "/application",
  job:{id:"ashby:" + uuid, company:"Company", title:"Analyst"},
  values:{first:"Ada",last:"Example",full:"Ada Example",email:"ada@example.test",phone:"+44 123 456",
    linkedin:"https://www.linkedin.com/in/example-123",github:"https://github.com/ada",portfolio:"https://ada.example/",city:"London"},
  expires_at:now + 600_000
};

test("only loopback HTTP Autofill URLs with one job query are eligible", () => {
  for (const host of ["localhost", "127.0.0.1", "[::1]"]) {
    assert.equal(localJob("http://" + host + ":8877/autofill?job=ashby%3Agood"),"ashby:good");
  }
  for (const url of ["https://localhost/autofill?job=1","http://localhost/autofill?job=1&job=2",
    "http://localhost/autofill?job=1&x=1","http://localhost/autofill?job=", "http://localhost/autofill/?job=1",
    "http://localhost/autofill?job=1#x","http://127.0.0.1.test/autofill?job=1","http://user@127.0.0.1/autofill?job=1",
    "http://192.168.0.1/autofill?job=1","http://localhost/autofill?job=%0a1",undefined]) {
    assert.equal(localJob(url),null,String(url));
  }
});

test("the isolated reader needs the expected top-level local page and exactly one inert JSON script", () => {
  const url = new URL("http://localhost:8877/autofill?job=1");
  const inert = {localName:"script", getAttribute:()=>"application/json", hasAttribute:()=>false, textContent:JSON.stringify(packet)};
  const read = (scripts, location = url, expected = url.href, top = true) => {
    const window = {};
    window.top = top ? window : {};
    return vm.runInNewContext("(" + readPacket.toString() + ")(expected)", {
      expected, location, window, document:{querySelectorAll:() => scripts}
    });
  };
  assert.equal(read([inert]),inert.textContent);
  assert.equal(read([inert],url,url.href+"1"),null);
  assert.equal(read([inert],url,url.href,false),null);
  assert.equal(read([inert],new URL("https://localhost/autofill"),"https://localhost/autofill"),null);
  assert.equal(read([inert],new URL("http://localhost/jobs"),"http://localhost/jobs"),null);
  for (const scripts of [[],[inert,inert],[{...inert,localName:"div"}],
    [{...inert,getAttribute:()=>null}],[{...inert,hasAttribute:()=>true}],[{...inert,textContent:" ".repeat(8193)}]]) {
    assert.equal(read(scripts),null);
  }
});

test("the packet validator confirms the job, expiry, exact employer posting and profile values", () => {
  const validate = patch => validatePacket({...packet,...patch},packet.job.id,now);
  assert.deepEqual(validate({}),packet);
  assert.equal(validatePacket(packet,"wrong-job",now),null);
  for (const target of [
    packet.target+"?offsite=https://evil.test", packet.target+"#alternate", packet.target+"/",
    packet.target.replace("jobs.", "evil.jobs."), packet.target.replace("https://", "https://user@"),
    "https://jobs.lever.co/company/"+uuid, "https://jobs.ashbyhq.com/redirect",
    "https://jobs.lever.co/company/%2e%2e/company/"+uuid+"/apply"
  ]) assert.equal(validate({target}),null,target);
  for (const expires_at of [now - 1,now,now + 30 * 60_000 + 1,Infinity,String(now + 100)]) {
    assert.equal(validate({expires_at}),null);
  }
  for (const values of [undefined,[],{...packet.values, city:"\u202eLondon"},
    {...packet.values, portfolio:"javascript:alert(1)"},{...packet.values,github:"https://github.com/ada/repo"},
    {...packet.values,linkedin:"https://linkedin.com.bad.test/in/ada"},{...packet.values,phone:" "+packet.values.phone},
    {...packet.values, first:"A".repeat(101)},{...packet.values,phone:null}]) {
    assert.equal(validate({values}),null);
  }
});

test("a portal packet needs an exact Lever form, approved version and PDF fingerprint", () => {
  const target = "https://jobs.lever.co/example/" + uuid + "/apply";
  const portal = {version_id:4,pdf_sha256:"a".repeat(64)};
  const valid = {...packet, target, portal};
  assert.deepEqual(validatePacket({...valid,source:{tabId:123}}, packet.job.id, now),valid);
  assert.equal(validatePacket({...packet,portal}, packet.job.id, now),null);
  for (const malformed of [null, [], {}, {...portal,version_id:0}, {...portal,version_id:"4"},
    {...portal,version_id:1.1}, {...portal,pdf_sha256:"short"}, {...portal,pdf_sha256:"A".repeat(64)}])
    assert.equal(validatePacket({...valid,portal:malformed},packet.job.id,now),null);
});
