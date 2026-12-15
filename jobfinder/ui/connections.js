'use strict';

const $ = selector => document.querySelector(selector);
const sources = {
  links: {title:'Paste links', help:'Bring in job posts from chats, email or social feeds. Paste just the public URLs.'},
  linkedin: {title:'LinkedIn', help:'Paste direct job links or public posts. You can also import a saved job alert from Email file.'},
  whatsapp: {title:'WhatsApp', help:'Copy public posting links from the messages you choose. RoleTrail cannot read your WhatsApp inbox or group history.'},
  eml: {title:'Email file', help:'Select one saved .eml alert. The app extracts supported job URLs locally and discards the email content.'},
  gmail: {title:'Gmail', help:'Read up to 10 messages from a custom label you apply to job alerts. The read-only permission covers your whole mailbox.',
    setup:'Connect a Google Desktop app from Account setup, then choose the job-alert label to preview here.',
    field:'Custom Gmail label', example:'RoleTrail'},
  telegram: {title:'Telegram', help:'Read links forwarded to a dedicated bot from your own private chat. This checks up to 100 updates without acknowledging them.',
    setup:'Add your dedicated intake bot and Telegram user ID in Account setup. Forward a link to the bot to preview it here.'},
  instagram: {title:'Instagram', help:'Look up one hashtag and review up to 10 public post links. Private feeds and direct messages stay outside this search.',
    setup:'Add your professional account ID and authorized Meta token in Account setup. You can also paste individual post or reel links.',
    field:'Hashtag', example:'bangalorejobs'},
  x: {title:'X / Twitter', help:'Search 10 recent posts for original post links and supported job links. Your X developer plan may charge for this request.',
    setup:'Add your app bearer token in Account setup. Check that your X plan includes recent search.',
    field:'Search query', example:'"backend engineer" hiring Bengaluru -is:retweet'}
};
let selected, overview, review, busy = false, version = 0;

function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function link(title, url) {
  const el = node('a',title);
  el.href = url;
  if (url.startsWith('https://')) {
    el.target = '_blank';
    el.rel = 'noopener noreferrer';
  }
  return el;
}
function feedback(text='', error=false) {
  $('#feedback').textContent = text;
  $('#feedback').classList.toggle('error',error);
  $('#feedback').hidden = !text;
}
async function request(url, body) {
  const r = await fetch(url, body ? {
    method:'POST', headers:{'Content-Type':'application/json','X-RoleTrail':'local'}, body:JSON.stringify(body)
  } : {});
  const result = await r.json().catch(() => null);
  if (!r.ok || !result) throw new Error(typeof result?.detail === 'string' ? result.detail : 'The local app could not complete this request.');
  return result;
}
function clearPreview() {
  review = null;
  $('#choices').replaceChildren();
  $('#results').hidden = true;
  feedback();
}
function allowPreview() {
  const field = $('#value');
  const hasInput = !field || (field.type === 'file' ? field.files.length : field.value.trim());
  $('#preview').disabled = busy || $('#inputs').hidden || !hasInput || ($('#consent') && !$('#consent').checked);
}
function drawInput() {
  const info = sources[selected];
  const state = overview?.intake[selected]?.state;
  const disabled = state === 'disabled' || (selected === 'x' && !state);
  const needsSetup = info.setup && state !== 'configured';
  $('#intake-title').textContent = info.title;
  $('#help').textContent = info.help;
  $('#intake-state').textContent = !info.setup ? 'Local import' :
    !overview ? 'Checking settings' : needsSetup ? 'Setup needed' : 'Settings present';
  $('#intake-state').className = 'state ' + (state || '');
  $('#setup').hidden = !needsSetup;
  $('#inputs').hidden = Boolean(needsSetup);
  $('#intake-form .form-actions').hidden = Boolean(needsSetup);
  $('#inputs').replaceChildren();
  if (disabled) {
    $('#intake-state').textContent = 'Planned for V2';
    $('#help').textContent = overview?.intake[selected]?.reason || 'Use Paste links to save public X posts.';
    $('#setup').hidden = true;
    $('#preview').disabled = true;
    return;
  }
  if (needsSetup) {
    $('#configure-source').href = '/settings/connections#' + selected;
    $('#preview').disabled = true;
    $('#setup-note').textContent = info.setup;
    return;
  }
  if (selected !== 'telegram') {
    const isFile = selected === 'eml';
    const field = node(info.field || isFile ? 'input' : 'textarea');
    field.id = 'value';
    field.required = true;
    field.spellcheck = false;
    if (isFile) {
      field.type = 'file';
      field.accept = '.eml,message/rfc822';
    } else {
      field.placeholder = info.example || 'Paste one or more links here';
      field.maxLength = info.field ? ({gmail:225,x:512,instagram:100})[selected] : 65536;
    }
    const label = node('label',info.field || (isFile ? 'Saved email · 2 MB maximum' : 'Public job or post links'));
    label.htmlFor = field.id;
    $('#inputs').append(label, field);
    if (!info.setup) $('#inputs').append(node('p',isFile ?
      'Only supported direct posting links are saved. Tracking redirects are skipped.' :
      'Supports LinkedIn, Indeed, X, Instagram, Telegram, Naukri and common employer boards.'));
  }
  if (info.setup) {
    const consent = node('input');
    consent.type = 'checkbox';
    consent.id = 'consent';
    const label = node('label',undefined,'consent');
    label.append(consent,document.createTextNode('Allow this one request to ' + info.title + '. It may use provider quota.'));
    $('#inputs').append(label);
  }
  $('#preview').textContent = info.setup ? 'Fetch preview' : 'Preview links';
  $('#local-note').textContent = info.setup ? 'Only selected links will be saved' : 'No account required';
  allowPreview();
}
function route() {
  const hash = location.hash.slice(1);
  const panel = ['boards','delivery'].includes(hash) ? hash : 'inbound';
  document.querySelectorAll('[data-panel]').forEach(tab => {
    const active = tab.dataset.panel === panel;
    if (active) tab.setAttribute('aria-current','page');
    else tab.removeAttribute('aria-current');
    $('#panel-' + tab.dataset.panel).hidden = !active;
  });
  const item = panel === 'inbound' ? (Object.hasOwn(sources,hash) ? hash : 'links') : null;
  const same = item === selected;
  document.querySelectorAll('[data-source]').forEach(el => {
    if (el.dataset.source === item) el.setAttribute('aria-current','true');
    else el.removeAttribute('aria-current');
  });
  const rail = $('.rt-rail [href="/connections"]');
  const alerts = $('.rt-rail [href="/connections#delivery"]');
  rail.removeAttribute('aria-current');
  alerts.removeAttribute('aria-current');
  (panel === 'delivery' ? alerts : rail).setAttribute('aria-current','page');
  $('#rt-open').checked = false;
  if (same) return;
  version++;
  selected = item;
  clearPreview();
  if (selected) drawInput();
  else $('#inputs').replaceChildren();
}
const healthLink = $('#site-nav [data-page="coverage"]');
if (healthLink) {
  $('#board-action').href = healthLink.href;
  $('#board-action').textContent = 'View source health →';
}

function listBoards(data) {
  $('#board-count').textContent = data.board_count + ' configured endpoints. ' + (healthLink
    ? 'Open source health to see which employers returned jobs.' : 'Check the scan history below for coverage.');
  const run = data.scan.latest;
  const success = data.scan.last_success;
  const stamp = time => new Date(time).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'});
  $('#last-check').textContent = data.history_unavailable ? 'Check the local database before reading scan history.' :
    !run ? 'No scan recorded yet. Start a scan from ' + (healthLink ? 'Source health' : 'Discover') + '.' :
    'Last attempt ' + stamp(run.finished || run.started) + ' · ' + (data.scan.interrupted ? 'interrupted' : run.state) +
    ' · ' + run.successful + ' successful checks · ' + run.failures + ' failed. ' +
    (run.state !== 'ok' ? (success ? 'Last complete scan ' + stamp(success.finished) + '. ' : '') + 'Previous listings are retained.' : '');
  const list = $('#board-list');
  list.replaceChildren();
  for (const board of data.boards) {
    const row = node('div',undefined,'entry');
    const feed = board.group === 'Search feeds';
    if (feed && !list.querySelector('h2')) list.append(node('h2','Search feeds'));
    row.append(node('strong',board.label), node('span',feed ? 'Search feed' : 'Employer postings'),
      node('span',board.enabled ? board.count + (board.count === 1 ? ' endpoint' : ' endpoints') : 'Off'));
    list.append(row);
  }
}
async function readOverview() {
  const before = overview;
  try {
    overview = await request('/api/sources/overview');
    const data = overview.research;
    $('#health').hidden = !overview.history_unavailable;
    $('#health').textContent = 'Some local history could not be read. Check the database before importing.';
    $('#queue-count').textContent = overview.history_unavailable ? '' : String(data.pending);
    $('#recent').replaceChildren(...data.recent.map(item => {
      const row = node('div',undefined,'saved-link');
      row.append(node('strong',item.platform),link(item.url,item.url));
      return row;
    }));
    if (!data.recent.length) $('#recent').append(node('p', data.pending ?
      'Open the inbox to review other saved leads.' : 'Links you save will appear here for employer review.'));
    listBoards(overview);
    if (selected && sources[selected].setup && !before) drawInput();
  } catch {
    $('#health').hidden = false;
    $('#health').textContent = 'Source settings could not be loaded. Reload to retry. You can still preview pasted links.';
    $('#last-check').textContent = 'Scan history unavailable.';
    $('#recent').textContent = 'Recent links unavailable.';
    if (selected && sources[selected].setup) $('#intake-state').textContent = 'Status unavailable';
  }
}
function updateSelection() {
  const checked = $('#choices').querySelectorAll(':checked').length;
  $('#save').disabled = busy || !checked;
  $('#save').textContent = 'Save ' + checked + ' to inbox';
  $('#select-all').textContent = checked === review.items.length ? 'Clear selection' : 'Select all';
}
function showResult(result) {
  if (!result.items.length) {
    feedback('No supported links found. Try a direct job or public post URL.' + (result.more ? ' More results remain at the source.' : ''));
    return;
  }
  review = result;
  const choices = result.items.map(({platform,url,kind},i) => {
    const row = node('div',undefined,'choice');
    const label = node('label');
    const checkbox = node('input');
    checkbox.type='checkbox';
    checkbox.value=String(i);
    checkbox.checked=true;
    label.append(checkbox,document.createTextNode(platform + (kind === 'social' ? ' post' : ' job')));
    row.append(label,link(url,url));
    return row;
  });
  $('#choices').replaceChildren(...choices);
  $('#results').hidden=false;
  $('#result-count').textContent = choices.length + (choices.length === 1 ? ' link to review' : ' links to review');
  feedback('Preview expires in 15 minutes.' + (result.more ? ' Only the first batch is shown.' : ''));
  updateSelection();
  $('#results').scrollIntoView({block:'nearest'});
}
async function getValue() {
  if (selected === 'telegram') return '';
  if (selected !== 'eml') return $('#value').value.trim();
  const file = $('#value').files[0];
  if (!file || file.size > 2000000) throw new Error('Choose an email file up to 2 MB.');
  return new Promise((resolve,reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('The file could not be read.'));
    reader.onload = () => resolve(reader.result.split(',')[1] || '');
    reader.readAsDataURL(file);
  });
}
function freeze(yes) {
  busy = yes;
  $('#inputs').querySelectorAll('input,textarea').forEach(el => el.disabled = yes);
  $('#results').querySelectorAll('input,button').forEach(el => el.disabled = yes);
  allowPreview();
}
$('#intake-form').addEventListener('input', () => {clearPreview();allowPreview();});
$('#intake-form').addEventListener('submit',async event => {
  event.preventDefault();
  if (busy || !selected || $('#preview').disabled) return;
  const current = version, source = selected;
  const live = $('#consent')?.checked || false;
  clearPreview();
  freeze(true);
  feedback(live ? 'Reading this source…' : 'Checking links locally…');
  try {
    const value = await getValue();
    if (current !== version) return;
    const result = await request('/api/intake/preview',{source,value,live});
    if (current === version) {
      $('#intake-form').reset();
      showResult(result);
    }
  } catch (e) {
    if (current === version) feedback(e.message,true);
  } finally {
    if ($('#consent')) $('#consent').checked = false;
    freeze(false);
    if (review) updateSelection();
  }
});
$('#choices').addEventListener('change',updateSelection);
$('#select-all').addEventListener('click',() => {
  const boxes = [...$('#choices').querySelectorAll('input')];
  const all = boxes.every(box => box.checked);
  boxes.forEach(box => box.checked = !all);
  updateSelection();
});
$('#discard').addEventListener('click',clearPreview);
$('#save').addEventListener('click',async () => {
  if (!review || busy) return;
  const indices = [...$('#choices').querySelectorAll(':checked')].map(box => Number(box.value));
  if (!indices.length) return;
  const current = version;
  freeze(true);
  try {
    const result = await request('/api/intake/save',{token:review.token,indices});
    if (version === current) {
      clearPreview();
      feedback(result.added + ' new · ' + result.skipped + ' already saved.');
      $('#feedback').append(link('Review in inbox →','/leads#signals'));
    }
    await readOverview();
  } catch(e) {
    if (version === current) { clearPreview(); feedback(e.message,true); }
  } finally { freeze(false); }
});
$('#digest').addEventListener('click',async () => {
  const target = $('#digest-body');
  target.hidden = false;
  target.textContent = 'Preparing local preview…';
  $('#digest').disabled = true;
  try {
    const result = await request('/api/sources/digest');
    target.replaceChildren(node('h3','Preview only · ' + result.day),node('p','WhatsApp · ' + result.whatsapp),
      node('p','Email · ' + result.email.eligible + ' eligible and ' + result.email.review + ' to review in unsent results.'),
      node('p','Telegram · ' + result.telegram.eligible + ' eligible and ' + result.telegram.review + ' to review before message limits.'));
  } catch(e) { target.textContent = e.message; }
  finally { $('#digest').disabled = false; }
});
window.addEventListener('hashchange',route);
route();
readOverview();
