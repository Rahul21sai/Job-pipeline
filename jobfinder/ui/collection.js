'use strict';
const $ = id => document.getElementById(id);
const sources = {
  boards: ['Employer boards', '', 'Scan enabled employer boards for openings.'],
  gmail: ['Gmail', 'Custom Gmail label', 'Collect job links from messages under this label.'],
  telegram: ['Telegram', '', 'Collect links forwarded to your configured Telegram bot.'],
  x: ['X / Twitter', 'Search query', 'Collect links from matching recent posts.'],
  instagram: ['Instagram', 'Hashtag', 'Collect links from recent media for one hashtag.']
};
const states = {ok:'Completed', busy:'Scan already active', failed:'Failed', partial:'Partial results',
  reconfigured:'Settings changed', interrupted:'Interrupted', running:'Running'};
let records = [], editing = '', saving = false, requestNumber = 0;
function el(tag, value, cls) {
  const elem = document.createElement(tag);
  if (value !== undefined) elem.textContent = value;
  if (cls) elem.className = cls;
  return elem;
}
function localTime(value) {
  const date = new Date(value);
  return value && Number.isFinite(date.getTime()) ? date.toLocaleString([], {dateStyle:'medium',timeStyle:'short'}) : '';
}
function render(data) {
  records = data.schedules;
  const focusSource = document.activeElement?.dataset?.edit;
  const rows = records.filter(r => sources[r.source]).map(r => {
    const row = el('div', undefined, 'schedule'), name = el('div');
    if (r.disabled_reason) {
      row.append(el('strong', 'X search · V2'), el('small', r.disabled_reason, 'timing'));
      return row;
    }
    name.append(el('strong', sources[r.source][0]), el('small', r.running ? 'Running' : r.enabled ? 'Enabled' : 'Paused'));
    const timing = el('div', undefined, 'timing');
    timing.append(el('small', r.enabled ? 'Next check · ' + (localTime(r.next_run_at) || 'Pending') : 'Schedule paused'));
    if (r.last_finished_at) timing.append(el('small', (states[r.last_state] || 'Checked') + ' · ' + localTime(r.last_finished_at)));
    if (r.failures) timing.append(el('small', 'Consecutive incomplete runs · ' + r.failures));
    const edit = el('button', 'Edit'); edit.type = 'button'; edit.dataset.edit = r.source;
    edit.setAttribute('aria-label','Edit '+sources[r.source][0]+' schedule');
    edit.disabled = saving;
    edit.onclick = () => openEditor(r);
    row.append(name, timing, edit); return row;
  });
  $('schedules').replaceChildren(...rows);
  if (focusSource) document.querySelector('[data-edit="'+focusSource+'"]')?.focus();
  const receipts = data.runs.filter(r => sources[r.source]).map(r => {
    const line = el('div', undefined, 'receipt');
    const stamp = el('time', localTime(r.finished_at || r.started_at));
    stamp.dateTime = r.finished_at || r.started_at;
    line.append(el('strong', sources[r.source][0]), el('span', (states[r.state] || r.state) +
      (r.finished_at ? ' · '+ r.added +' added / '+ r.received +' observed' : '')), stamp);
    return line;
  });
  $('receipts').replaceChildren(...(receipts.length ? receipts : [el('p','Run history will appear after the first collection.')]));
}
async function refresh() {
  if (saving) return;
  const n = ++requestNumber;
  try {
    const res = await fetch('/api/collection', {cache:'no-store'});
    if (!res.ok) throw Error();
    const data = await res.json();
    if (n !== requestNumber) return;
    render(data); $('status').textContent = ''; $('retry').hidden = true;
  } catch {
    if (n !== requestNumber) return;
    $('status').textContent = 'Could not refresh collection status. Check that RoleTrail is running on this computer.';
    $('retry').hidden = false;
  }
}
function openEditor(r) {
  if (saving || r.disabled_reason) return;
  editing = r.source;
  const [label, field, help] = sources[editing];
  $('editor').hidden=false; $('title').textContent=label+' schedule'; $('title').focus();
  $('help').textContent=help+' Enabling a schedule makes the first check due immediately.';
  $('interval').value=r.interval_minutes; $('scope').hidden=!field; $('scope-label').textContent=field;
  $('value').value=r.value || ''; $('value').required=Boolean(field); $('value').disabled=!field;
  $('save').textContent=r.enabled ? 'Save schedule' : 'Enable schedule'; $('pause').hidden=!r.enabled;
  $('form-status').textContent='';
}
function closeEditor() {
  $('editor').hidden=true;
  document.querySelector('[data-edit="'+editing+'"]')?.focus(); editing='';
}
async function update(enabled) {
  if (saving || !editing) return;
  const current = records.find(r => r.source === editing);
  const payload = enabled ? {enabled,interval_minutes:Number($('interval').value),value:$('value').value.trim()}
    : {enabled,interval_minutes:current.interval_minutes,value:current.value};
  saving=true; ++requestNumber; $('form-status').textContent='Saving…';
  document.querySelectorAll('#editor button,[data-edit]').forEach(b => b.disabled=true);
  try {
    const res = await fetch('/api/collection/'+editing, {method:'POST',
      headers:{'Content-Type':'application/json','X-RoleTrail':'local'},body:JSON.stringify(payload)});
    const data = await res.json();
    if (!res.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Could not save the schedule.');
    saving=false; render(data);
    $('status').textContent=sources[editing][0]+(enabled ? ' schedule saved.' : ' collection paused.'); closeEditor();
  } catch (err) {
    $('form-status').textContent=err.message || 'Could not save the schedule. Try again.';
  } finally {
    saving=false; document.querySelectorAll('#editor button,[data-edit]').forEach(b => b.disabled=false);
  }
}
$('editor').onsubmit=e=>{e.preventDefault();update(true);};
$('pause').onclick=()=>update(false); $('cancel').onclick=closeEditor; $('retry').onclick=refresh;
document.addEventListener('visibilitychange',()=>{if (!document.hidden) refresh();});
setInterval(()=>{if (!document.hidden) refresh();},30000);
refresh();
