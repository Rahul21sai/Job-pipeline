import assert from "node:assert/strict";
import {test} from "node:test";
import vm from "node:vm";
import {inspectOrFill} from "../extension/assist.mjs";

// Exercise the serialized injection function in an isolated context just as Chromium does.
// The optional HTML fixture covers the native browser equivalents of these DOM contracts.
function fixture(specs, formCount = 1, opts={}) {
  class Input {
    constructor(o) {Object.assign(this, {name:"",id:"",type:"text",hidden:false,visible:true,
      maxLength:-1,readOnly:false,disabled:false,isConnected:true,events:[],form:null,group:null,
      attrs:{},autocomplete:"",value:"",labels:[]},o); this.labels=o.labels || [{textContent:o.label}];}
    get value(){return this._value}
    set value(v){this._value=v}
    getAttribute(k){return this.attrs[k] ?? null}
    hasAttribute(k){return Object.hasOwn(this.attrs,k)}
    checkVisibility(){return this.visible}
    closest(q){return q.startsWith("[hidden]") ? (this.hidden ? this : null) : this.group}
    matches(q){return q===":disabled" && this.disabled}
    getBoundingClientRect(){return {height:24,width:180}}
    dispatchEvent(e){this.events.push(e.type)}
  }
  const orig = specs.map(s=>new Input(s));
  const makeForm=els=>{const f={querySelectorAll:q=>q==="input"?els:[]};els.forEach(e=>e.form=f);return f;};
  const forms = Array.from({length:formCount},(_,i) => makeForm(i ? specs.map(s=>new Input(s)) : orig));
  const href="https://job-boards.greenhouse.io/test/jobs/10";
  const w={};w.top = opts.iframe?{}:w;
  const ctx=vm.createContext({HTMLInputElement:Input, document:{forms,getElementById:id=>opts.labels?.[id]}, window:w, location:{href}, Event, getComputedStyle:()=>({display:"block",visibility:"visible",opacity:"1"})});
  const apply=vm.runInContext("("+inspectOrFill.toString()+")",ctx);
  return {els:orig,run:(v,write=false,url=href)=>apply(url,v,write)};
}
const blank=[{label:"First name *"},{label:"Email address",type:"email"}];
test("preview classifies only exact eligible labels and preserves all values",()=>{
  const f=fixture([...blank,{label:"First name",visible:false},{label:"Company email"},{label:"Phone",disabled:true,type:"tel"},
    {label:"Full name",readOnly:true},{label:"First name",id:"referrer_given"},{label:"Email",type:"file"},
    {label:"Phone number",hidden:true},{label:"Last name",value:"Existing"}]);
  const p=f.run({first:"Test",email:"candidate@example.test",last:"Example",phone:"1"});
  assert.equal(p.fields.first,"ready"); assert.equal(p.fields.email,"ready"); assert.equal(p.fields.phone,"not found");
  assert.equal(p.fields.last,"already filled — unchanged");
  assert.equal(f.els[0].value,""); assert.equal(f.els[1].events.length,0);
});
test("fill handles user edits, explicit opt-ins and controlled form events",()=>{
  const f=fixture([...blank,{label:"Full name"},{label:"Phone number",type:"tel",maxLength:3}]);
  const values={first:"Test",email:"candidate@example.test",phone:"9999"};
  f.run(values); f.els[0].value="My edit";
  const r=f.run(values,true);
  assert.equal(f.els[0].value,"My edit"); assert.equal(r.fields.first,"already filled — unchanged");
  assert.equal(f.els[1].value,values.email); assert.deepEqual(f.els[1].events,["input","change"]);
  assert.equal(r.fields.phone,"too long — skipped"); assert.equal(r.fields.full,"no usable value supplied");
});
test("ignore reference group, mislabeled fields, attachments and unrelated answers",()=>{
  const referral={querySelector:()=>({textContent:"REFERENCE contact"}),getAttribute:()=>null};
  const f=fixture([...blank,{label:"First name",group:referral},{label:"Email",attrs:{"aria-label":"Reference email"}},
    {label:"Resume",type:"file"},{label:"Phone",type:"checkbox"},{label:"Eligibility question",autocomplete:"name"},
    {labels:[],attrs:{"aria-labelledby":"tel"},type:"tel"}],1,{labels:{tel:{textContent:"Phone number"}}});
  const r=f.run({first:"A",email:"candidate@example.test",phone:"555"},true);
  assert.equal(r.fields.phone,"filled — review on page");assert.equal(f.els[7].value,"555");
  assert.ok(f.els.slice(2,7).every(el=>el.value==="" && !el.events.length));
});
test("ambiguous controls, unsupported forms, other tabs and frames are rejected",()=>{
  const f=fixture([...blank,{label:"First name"}]);
  assert.equal(f.run({first:"A"},true).fields.first,"ambiguous — skipped");
  assert.ok(f.els.every(el=>el.value===""));
  assert.ok(f.run({first:"A"},true,"https://jobs.ashbyhq.com/").error);
  assert.ok(fixture(blank,2).run({},true).error); assert.ok(fixture([blank[0]]).run({},true).error);
  assert.ok(fixture(blank,1,{iframe:true}).run({},true).error);
});
