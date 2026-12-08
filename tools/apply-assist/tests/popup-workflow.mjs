import assert from "node:assert/strict";
import {test} from "node:test";

async function popup(initialUrl, previewFields = {first:"ready",email:"already filled — unchanged"}) {
  const elements = new Map();
  class Element {
    constructor(id){this.id=id;this.value="";this.disabled=false;this.hidden=true;this.textContent="";this.events={};this.items=[];}
    addEventListener(k,v){this.events[k]=v}
    replaceChildren(){this.items=[]}
    append(el){this.items.push(el)}
    reportValidity(){return true}
  }
  const $=id=>{if (!elements.has(id)) elements.set(id,new Element(id));return elements.get(id);};
  globalThis.document={getElementById:$,createElement:()=>new Element("")};
  const calls=[], state={url:initialUrl,during:null};
  globalThis.chrome={tabs:{query:async()=>[{id:22,url:initialUrl}],get:async()=>({id:22,url:state.url})},
    scripting:{executeScript:async opts=>{calls.push(opts);if (state.during) state.during();return [{documentId:"doc1",result:{fields:previewFields}}];}}};
  await import(new URL("../extension/popup.mjs?case="+Math.random(),import.meta.url));
  return {$,state,calls};
}
const allowed="https://boards.greenhouse.io/acme/jobs/10";
test("unsupported page receives zero injections even if an event is simulated",async()=>{
  const p=await popup("https://www.naukri.com/jobs");await p.$("preview").events.click();
  assert.equal(p.$("details").hidden,true);assert.equal(p.calls.length,0);
});
test("fill is pinned to the reviewed document and earlier eligible keys",async()=>{
  const p=await popup(allowed);p.$("first").value="Example";p.$("email").value="candidate@example.test";
  await p.$("fill").events.click();assert.equal(p.calls.length,0);
  await p.$("preview").events.click();assert.equal(p.$("fill").disabled,false);
  await p.$("fill").events.click();
  assert.deepEqual(p.calls[0].target,{tabId:22,frameIds:[0]});assert.deepEqual(p.calls[1].target,{tabId:22,documentIds:["doc1"]});
  assert.deepEqual(p.calls[1].args,[allowed,{first:"Example"},true]); assert.equal(p.$("fill").disabled,true);
});
test("an edited profile or a navigation invalidates the preview",async()=>{
  const p=await popup(allowed);p.$("first").value="Before";
  p.state.during=()=>{p.$("first").value="After";p.$("first").events.input();};
  await p.$("preview").events.click();assert.equal(p.$("fill").disabled,true);await p.$("fill").events.click();assert.equal(p.calls.length,1);
  p.state.during=null;await p.$("preview").events.click();p.state.url="https://boards.greenhouse.io/acme/jobs/20";
  await p.$("fill").events.click();assert.equal(p.calls.length,2);assert.equal(p.$("fill").disabled,true);
});
