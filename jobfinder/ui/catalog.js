(() => {
'use strict';

const $ = selector => document.querySelector(selector);
const root = '/api/catalog/jobs';
const pageSize = 24;
const roles = [
  ['', 'All roles'], ['software', 'Software / SDE'], ['backend', 'Backend'],
  ['ai_ml', 'AI / ML'], ['agentic_ai', 'Agentic AI'], ['qa', 'QA / testing'], ['other', 'Other'],
];
const experience = [
  ['', 'Any experience'], ['entry', '0–2 yrs'], ['intermediate', '>2–4 yrs'],
  ['advanced', '>4 yrs'], ['unknown', 'Unclear'],
];
const broaderRoles = [
  ['design', 'Design'], ['product', 'Product'], ['data', 'Data and analytics'],
  ['finance', 'Finance'], ['hr', 'People and HR'], ['operations', 'Operations'],
  ['commercial', 'Sales and marketing'], ['security', 'Security'],
  ['infrastructure', 'Infrastructure'], ['support', 'Support'],
];
let roleOptions = [...roles, ...broaderRoles];
let currentFacets = {};
const feedTotals = new Map();
const localCatalog = Boolean($('.capture')) && /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
const workModes = [
  ['', 'Any work mode'], ['remote', 'Remote'], ['hybrid', 'Hybrid'],
  ['onsite', 'On-site'], ['unknown', 'Not stated'],
];
const locations = [
  ['', 'Any location'], ['india', 'India · local listing'], ['remote_india', 'Remote · India'],
  ['remote_worldwide', 'Remote · Worldwide'],
  ['remote_us', 'Remote · US location'], ['remote_other', 'Remote · other countries or regions'],
  ['remote_unknown', 'Remote · eligibility unclear'], ['international', 'Outside India · local listing'],
  ['unknown', 'Work location unclear'],
];
const filters = {role_family: roles, experience, work_mode: workModes, location: locations};
const presets = {
  ai: ['AI', 'AI, machine learning and agentic AI titles across all sources.'],
  sde: ['SDE', 'Software development roles across all sources.'],
  backend: ['Backend', 'Backend and server-side engineering roles across all sources.'],
  startups: ['Startups', 'Companies with startup evidence in the reviewed market list.'],
  enterprise: ['Enterprise', 'Companies with Fortune 500 evidence in the reviewed market list.'],
  international_remote: ['International remote', 'Worldwide and overseas remote roles. Check country restrictions before applying.'],
};
const sortLabels = {
  relevance: ['Relevance', 'Lowest relevance'], newest: ['Recently detected', 'Oldest detection'],
  title: ['Job title A–Z', 'Job title Z–A'], company: ['Company A–Z', 'Company Z–A'],
  location: ['Location A–Z', 'Location Z–A'], status: ['Status A–Z', 'Status Z–A'],
  posted: ['Recently posted', 'Oldest posting'], updated: ['Last seen', 'Earliest last seen'],
  source: ['Source A–Z', 'Source Z–A'], mode: ['Work mode A–Z', 'Work mode Z–A'],
};
const defaultDirection = sort => ['relevance', 'newest', 'posted', 'updated'].includes(sort) ? 'desc' : 'asc';
const effectiveSort = () => state.sort || (state.view === 'all' && !state.q ? 'newest' : 'relevance');
const effectiveDirection = () => state.direction || defaultDirection(effectiveSort());
const columnDefs = {
  title: ['Role', 'minmax(var(--cw-title,180px),2.4fr)', 'title'],
  company: ['Company', 'minmax(var(--cw-company,130px),1.55fr)', 'company'],
  location: ['Location', 'minmax(var(--cw-location,110px),1.25fr)', 'location'],
  fit: ['Profile fit', 'minmax(var(--cw-fit,105px),1fr)'],
  status: ['Status', 'minmax(var(--cw-status,102px),1fr)', 'status'],
  posted: ['Posted', 'minmax(var(--cw-posted,88px),.95fr)', 'posted'],
  detected: ['Detected', 'minmax(var(--cw-detected,102px),1fr)', 'newest'],
  mode: ['Work mode', 'minmax(120px,1fr)', 'mode'],
  experience: ['Experience', 'minmax(116px,1fr)'],
  pay: ['Compensation', 'minmax(160px,1.35fr)'],
  skills: ['Skills', 'minmax(155px,1.25fr)'],
  source: ['Source', 'minmax(145px,1.2fr)', 'source'],
  last: ['Last seen', 'minmax(102px,1fr)', 'updated'],
};
const defaultColumns = ['title', 'company', 'location', 'fit', 'status', 'posted', 'detected'];
const columnKey = 'roletrail-catalog-columns-v1';
const viewKey = 'roletrail-catalog-views-v1';
const layoutKey = 'roletrail-results-layout';
const clearFilters = {q: '', role_family: '', experience: '', work_mode: '', location: '', preset: ''};
const storageList = key => {
  try {
    const value = JSON.parse(readPreference(key));
    if (Array.isArray(value)) return value;
  } catch {}
  return [];
};
const checkedColumns = list => Array.isArray(list) && list.includes('title')
  ? [...new Set(list.filter(key => Object.hasOwn(columnDefs, key)))] : [...defaultColumns];
let columns = checkedColumns(storageList(columnKey));
let savedViews = storageList(viewKey).filter(view => typeof view?.name === 'string' && typeof view?.query === 'string');
const fitLabels = {matches: 'Matches', outside: 'Off target', review: 'Review', unavailable: 'Unchecked'};
let listLoaded = false;
let lastSnapshot = '';
let lastRead = 0;

const inactive = new Set(['closed', 'expired', 'archived', 'withdrawn', 'delisted']);
const sourceKinds = {
  official: 'Employer career board', discovery: 'Job board or feed',
  manual: 'Added by hand', unknown: 'Source unclassified',
};
let state = readState();
let listRequest;
let detailRequest;
let searchTimer;
let scanRunning = false;
let listJobs = [];
let detailJob;
let restoreJob = '';
const bookmarkPending = new Set();


function safe(value) {
  const escapes = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
  return String(value ?? '').replace(/[&<>"']/g, character => escapes[character]);
}

function icon(name) {
  return `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
}

function readState(search = location.search) {
  const params = new URLSearchParams(search);
  const saved = params.get('saved') === 'true';
  const view = params.get('view') === 'all' || saved ? 'all' : 'for_you';
  const query = {
    view, saved, q: (params.get('q') || '').slice(0, 150),
    sort: Object.hasOwn(sortLabels, params.get('sort')) ? params.get('sort') : '',
    direction: ['asc', 'desc'].includes(params.get('direction')) ? params.get('direction') : '',
    preset: Object.hasOwn(presets, params.get('preset')) ? params.get('preset') : '',
    page: Math.min(100000, Number(params.get('page')) || 1),
    job: (params.get('job') || '').slice(0, 240),
  };
  if (!Number.isInteger(query.page) || query.page < 1) query.page = 1;
  for (const [field, options] of Object.entries(filters)) {
    const selected = params.get(field) || '';
    if (field === 'role_family') {
      query[field] = /^[a-z_]{1,40}$/.test(selected) ? selected : '';
    } else {
      query[field] = options.some(([value]) => value === selected) ? selected : '';
    }
  }
  return query;
}

function urlFor(query) {
  const params = new URLSearchParams();
  if (query.view === 'all') params.set('view', 'all');
  if (query.saved) params.set('saved', 'true');
  for (const field of ['q', ...Object.keys(filters), 'preset', 'sort', 'direction', 'job']) {
    if (query[field]) params.set(field, query[field]);
  }
  if (query.page > 1) params.set('page', query.page);
  const search = params.toString();
  return '/jobs' + (search ? '?' + search : '');
}

function setState(changes, {replace = false, focus = false, preserveInput = false} = {}) {
  const query = {...state, ...changes};
  if ('sort' in changes && !('direction' in changes)) query.direction = '';
  if ('q' in changes && !preserveInput) $('#query').value = query.q;
  if (urlFor(query) === urlFor(state)) return;
  state = query;
  history[replace ? 'replaceState' : 'pushState']({fromCatalog: Boolean(changes.job)}, '', urlFor(state));
  render({focus});
}

async function getJSON(url, options = {}) {
  const response = await fetch(url, {...options, headers: {Accept: 'application/json', ...options.headers}});
  if (!response.ok) {
    const error = new Error('Request failed');
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function controls() {
  $('#query').maxLength = 150;
  syncTheme(document.documentElement.dataset.theme);
  syncLayout(readPreference(layoutKey) === 'grid' ? 'grid' : 'list');
  $('#presets').innerHTML = Object.entries(presets).map(([key, [label, description]]) =>
    `<button type="button" data-preset="${key}" title="${description}">${label}</button>`).join('');
  $('#small-preset').innerHTML = '<option value="">All jobs</option>' +
    Object.entries(presets).map(([key, [label]]) => `<option value="${key}">${label}</option>`).join('');
  $('#small-preset').addEventListener('change', event => {
    const preset = event.target.value;
    if (preset) $(`[data-preset="${preset}"]`).click();
    else $('[data-field="view"][data-value="all"]').click();
  });
  $('#sort').innerHTML = Object.entries(sortLabels).map(([key, [label, opposite]]) =>
    `<option value="${key}">${label}</option><option value="${key}:reverse">${opposite}</option>`).join('');
  paintColumns();
  bindViews();
}

function readPreference(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function savePreference(key, value) {
  try { localStorage.setItem(key, value); return true; } catch { return false; }
}

function syncTheme(theme) {
  const dark = theme === 'dark';
  const button = $('#theme-toggle');
  button.innerHTML = icon('sun') + icon('moon');
  button.setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
  button.title = 'Switch theme';
}

function syncLayout(layout) {
  $('#cards').dataset.layout = layout;
  $('#columns').hidden = layout === 'grid';
  for (const button of document.querySelectorAll('.layout-toggle [data-layout]')) {
    button.setAttribute('aria-pressed', String(button.dataset.layout === layout));
  }
}

function showFilters(open) {
  $('#extra-filters').hidden = !open;
  $('#filters-toggle').setAttribute('aria-expanded', String(open));
}

function paintColumns(target) {
  const list = $('#column-list');
  const choices = [...columns, ...Object.keys(columnDefs).filter(key => !columns.includes(key))];
  list.innerHTML = choices.map((key, index) => {
    const enabled = columns.includes(key);
    const label = columnDefs[key][0];
    const move = (step, direction) => `<button type="button" class="icon-button" data-move="${step}" data-key="${key}"
      aria-label="Move ${label} ${direction}" ${columns[index + step] ? '' : 'disabled'}>${icon(direction)}</button>`;
    return `<div class="column-row"><label><input type="checkbox" data-column="${key}" ${enabled ? 'checked' : ''} ${key === 'title' ? 'disabled' : ''}>${label}</label>
      ${enabled ? move(-1, 'up') + move(1, 'down') : ''}</div>`;
  }).join('');
  if (target) {
    const control = list.querySelector(target);
    if (control && !control.disabled) control.focus();
    else list.querySelector('input:enabled,button:enabled')?.focus();
  }
}

function updateColumns(next, target) {
  columns = checkedColumns(next);
  savePreference(columnKey, JSON.stringify(columns));
  paintColumns(target);
  drawResults();
}

function currentViewQuery() {
  return urlFor({...state, job: '', page: 1}).split('?')[1] || '';
}

function viewButtons() {
  $('#my-views').innerHTML = savedViews.map(({name}, index) =>
    `<div class="view-item">
      <button type="button" data-open-view="${index}" title="Open ${safe(name)}">${icon('table')}<span>${safe(name)}</span></button>
      <button type="button" class="text-button" data-delete-view="${index}" aria-label="Delete ${safe(name)}">Delete</button>
    </div>`).join('');
}

function paintViewName() {
  const active = savedViews.find(view => view.query === currentViewQuery() && view.layout === $('#cards').dataset.layout &&
    JSON.stringify(view.columns) === JSON.stringify(columns));
  const label = active?.name || (savedViews.length ? 'My views' : 'Save view');
  const button = $('#view-toggle');
  button.querySelector('span').textContent = label;
  button.title = active ? `Current view · ${label}` : 'Manage saved views';
  button.querySelector('use').setAttribute('href', savedViews.length ? '#i-list' : '#i-plus');
}

function writeViews(next) {
  if (!savePreference(viewKey, JSON.stringify(next))) {
    $('#view-message').textContent = 'This browser could not save the change. Check storage permissions.';
    return false;
  }
  savedViews = next;
  viewButtons();
  paintViewName();
  return true;
}

function bindViews() {
  $('#view-toggle').addEventListener('click', () => {
    $('#view-name').value = '';
    $('#view-message').textContent = '';
    viewButtons();
    $('#view-editor').showModal();
  });
  $('#view-close').addEventListener('click', () => $('#view-editor').close());
  $('#view-form').addEventListener('submit', event => {
    event.preventDefault();
    const name = $('#view-name').value.trim();
    if (!name || savedViews.some(view => view.name.toLowerCase() === name.toLowerCase())) {
      $('#view-message').textContent = name ? 'This name is in use. Choose a different name.' : 'Enter a name.';
      $('#view-name').focus();
      return;
    }
    const record = {name, query: currentViewQuery(), columns, layout: $('#cards').dataset.layout};
    if (writeViews([...savedViews, record])) {
      $('#view-editor').close();
      $('#announcements').textContent = `Saved view ${name}.`;
    }
  });
  $('#my-views').addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    if ('deleteView' in button.dataset) {
      if (!button.dataset.confirm) {
        button.dataset.confirm = '1';
        button.textContent = 'Confirm delete';
        button.setAttribute('aria-label', 'Confirm delete ' + savedViews[button.dataset.deleteView].name);
        return;
      }
      if (writeViews(savedViews.filter((_, i) => i !== Number(button.dataset.deleteView)))) {
        $('#view-message').textContent = 'View deleted.';
        $('#view-name').focus();
      }
      return;
    }
    const record = savedViews[button.dataset.openView];
    clearTimeout(searchTimer);
    $('#view-editor').close();
    syncLayout(record.layout === 'grid' ? 'grid' : 'list');
    savePreference(layoutKey, $('#cards').dataset.layout);
    updateColumns(record.columns);
    setState(readState(record.query));
    paintViewName();
  });
  $('#column-list').addEventListener('change', event => {
    const {column} = event.target.dataset;
    if (!column || column === 'title') return;
    const next = columns.filter(key => key !== column);
    if (event.target.checked) next.push(column);
    updateColumns(next, `[data-column="${column}"]`);
  });
  $('#column-list').addEventListener('click', event => {
    const action = event.target.closest('[data-move]');
    if (!action) return;
    const {key, move} = action.dataset;
    const index = columns.indexOf(key);
    const next = [...columns];
    const destination = index + Number(move);
    next.splice(index, 1);
    next.splice(destination, 0, key);
    const step = next[destination + Number(move)] ? move : -Number(move);
    updateColumns(next, `[data-key="${key}"][data-move="${step}"]`);
  });
  $('#reset-columns').addEventListener('click', () => updateColumns(defaultColumns));
  document.addEventListener('click', event => {
    if (!event.target.closest('#columns')) $('#columns').open = false;
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && $('#columns').open) {
      $('#columns').open = false;
      $('#columns summary').focus();
    }
  });
}

function facetCount(field, value) {
  const options = currentFacets[field];
  if (!options?.length) return null;
  if (!value) return options.reduce((sum, option) => sum + option.count, 0);
  return options.find(option => option.value === value)?.count ?? null;
}

function facetButtons(field, options) {
  return options.map(([value, label]) => {
    const count = facetCount(field, value);
    return `<button type="button" data-field="${field}" data-value="${safe(value)}" aria-pressed="false"><span>${safe(label)}</span>${count == null ? '' : `<span class="facet-count" data-facet-count>${count.toLocaleString()}</span>`}</button>`;
  }).join('');
}

function optionsHTML(field, options) {
  return options.map(([value, label]) => {
    const count = facetCount(field, value);
    return `<option value="${safe(value)}">${safe(label)}${count == null ? '' : ` (${count.toLocaleString()})`}</option>`;
  }).join('');
}

function feedKey() {
  return state.saved ? 'saved' : state.view;
}

function paintFeedTotals() {
  for (const button of document.querySelectorAll('.views button')) {
    const feed = button.dataset.field === 'saved' ? 'saved' : button.dataset.value;
    const total = feedTotals.get(feed);
    const count = button.querySelector('.tab-count');
    count.hidden = total == null;
    count.textContent = total == null ? '' : total.toLocaleString();
  }
}

function paintActiveFilters() {
  const group = $('#active-filters');
  const entries = Object.entries({...filters, role_family: roleOptions})
    .filter(([field]) => state[field])
    .map(([field, options]) => [field, options.find(([value]) => value === state[field])?.[1] || state[field]]);
  if (state.q) entries.unshift(['q', state.q]);
  group.hidden = entries.length === 0;
  group.innerHTML = entries.map(([field, label]) =>
    `<button type="button" data-remove-filter="${field}" aria-label="Remove ${safe(label)} filter">${safe(label)}${icon('close')}</button>`
  ).join('');
}

function paintControls() {
  const inPersonalFeed = feedKey() === 'for_you';
  const visibleRole = ([value]) => !inPersonalFeed || ['', 'software', 'backend', 'ai_ml', 'agentic_ai', state.role_family].includes(value);
  const chips = roles.filter(visibleRole);
  const activeCategory = roleOptions.find(([value]) => value === state.role_family);
  if (activeCategory && !roles.some(([value]) => value === activeCategory[0])) chips.push(activeCategory);
  for (const [field, options, selector] of [
    ['role_family', chips, '#role-filters'], ['experience', experience, '#experience'],
  ]) {
    const group = $(selector);
    const markup = facetButtons(field, options);
    if (group.dataset.options !== markup) {
      const focused = group.contains(document.activeElement) ? document.activeElement.dataset.value : undefined;
      group.innerHTML = markup;
      group.dataset.options = markup;
      if (focused !== undefined) [...group.children].find(button => button.dataset.value === focused)?.focus();
    }
  }
  for (const [field, options] of [
    ['role_family', roleOptions.filter(visibleRole)], ['work_mode', workModes], ['location', locations],
  ]) {
    const select = $(`#${field}`);
    const markup = optionsHTML(field, options);
    if (select.dataset.options !== markup) {
      select.innerHTML = markup;
      select.dataset.options = markup;
    }
    select.value = state[field];
  }
  for (const button of document.querySelectorAll('[data-field]')) {
    const {field, value} = button.dataset;
    const pressed = field === 'view' ? !state.preset && !state.saved && state.view === value : String(state[field]) === value;
    button.setAttribute('aria-pressed', String(pressed));
  }
  for (const link of document.querySelectorAll('[data-feed-nav]')) {
    if (link.dataset.feedNav === feedKey()) link.setAttribute('aria-current', 'true');
    else link.removeAttribute('aria-current');
  }
  for (const button of document.querySelectorAll('[data-preset]')) {
    button.setAttribute('aria-pressed', String(state.preset === button.dataset.preset));
  }
  $('#small-preset').value = state.preset;
  $('#preset-caption').textContent = presets[state.preset]?.[0] || 'More';
  const sort = effectiveSort();
  $('#sort').value = sort + (effectiveDirection() === defaultDirection(sort) ? '' : ':reverse');
  for (const select of document.querySelectorAll('.select-control select')) {
    select.previousElementSibling.textContent = select.selectedOptions[0]?.textContent || '';
  }
  const count = Object.keys(filters).filter(field => state[field]).length;
  $('#filter-count').hidden = count === 0;
  $('#filter-count').textContent = count;
  $('#results-title').textContent = state.saved ? 'Saved jobs' : 'Openings';
  $('#feed-description').textContent = state.preset ? presets[state.preset][1] : state.saved ? 'Jobs you’ve bookmarked.'
    : inPersonalFeed ? 'Openings that match your search preferences.' : 'Openings from all configured sources.';
  paintActiveFilters();
  paintFeedTotals();
}

function dateLabel(value) {
  if (!value) return '';
  const raw = /^\d{4}-\d\d-\d\d$/.test(value) ? value + 'T00:00:00Z' : value;
  const date = new Date(raw);
  if (Number.isNaN(+date)) return '';
  return new Intl.DateTimeFormat(undefined, {month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'}).format(date);
}

const observationFormat = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata'
});

function observationLabel(value) {
  if (!value || !value.includes('T')) return dateLabel(value);
  const stamp = new Date(value);
  return Number.isNaN(+stamp) ? '' : observationFormat.format(stamp) + ' IST';
}

function employerMark(company) {
  return window.RoleTrail.employerMark(company);
}

function skills(items, limit) {
  if (!items?.length) return '';
  return `<div class="skills">${items.slice(0, limit).map(skill => `<span class="skill">${safe(skill)}</span>`).join('')}</div>`;
}

function experienceText(job) {
  const minimum = (job.experience_evidence || '').match(/^At least (\d+(?:\.\d+)?) years stated$/);
  if (minimum) return minimum[1] + (minimum[1] === '1' ? '+ yr' : '+ yrs');
  return job.experience === 'entry' ? 'Early career' : 'Experience unclear';
}

function meta(job) {
  const parts = [
    ['clock', experienceText(job)],
    ['briefcase', job.work_mode !== 'unknown' ? job.work_mode_label : ''],
    ['pin', job.location],
  ];
  return `<div class="meta">${parts.filter(([, value]) => value).map(
    ([name, value]) => `<span>${icon(name)}${safe(value)}</span>`
  ).join('')}</div>`;
}

function badges(job, detailed = false) {
  const items = [];
  if (job.match_reasons?.some(reason => reason === 'Matches a target title' || reason.startsWith('Target title:'))) {
    items.push(`<span class="badge">${icon('spark')}Target title</span>`);
  }
  if (job.source_kind === 'official') items.push(`<span class="badge">${icon('check')}Employer source</span>`);
  if (job.review_status === 'Needs review') items.push('<span class="badge neutral">Needs review</span>');
  if (job.status_label && (detailed || job.status !== 'captured')) {
    items.push(`<span class="badge neutral">${safe(job.status_label)}</span>`);
  }
  return items.length ? `<div class="badge-set">${items.join('')}</div>` : '';
}

function bookmarkButton(job, detail = false) {
  const label = job.saved ? 'Remove from saved jobs' : 'Save job';
  const className = detail ? 'button quiet' : 'bookmark';
  const body = detail ? safe(job.saved ? 'Saved' : 'Save job') : '';
  return `<button class="${className}" type="button" data-bookmark="${safe(job.id)}" aria-pressed="${Boolean(job.saved)}" aria-label="${safe(label)}" title="${safe(label)}"${bookmarkPending.has(job.id) ? ' disabled' : ''}>${icon('save')}${body}</button>`;
}

function displayTime(value, kind) {
  const full = observationLabel(value);
  if (!full) return `<span class="missing" title="${kind} time unavailable" aria-label="${kind} time unavailable">—</span>`;
  const stamp = new Date(value);
  const elapsed = Math.floor((Date.now() - stamp.getTime()) / 60000);
  let label = new Intl.DateTimeFormat('en-IN', {
    month: 'short', day: 'numeric', timeZone: 'Asia/Kolkata',
    year: stamp.getUTCFullYear() === new Date().getUTCFullYear() ? undefined : 'numeric'
  }).format(stamp);
  if (value.includes('T') && elapsed >= 0 && elapsed < 1440) {
    label = elapsed === 0 ? 'Just now' : elapsed < 60 ? `${elapsed}m ago` : `${Math.floor(elapsed / 60)}h ago`;
  }
  return `<time data-kind="${kind}" title="${kind} · ${safe(full)}" datetime="${safe(value)}" aria-label="${kind} · ${safe(full)}">${safe(label)}</time>`;
}

function cells(job, key) {
  const text = value => value ? `<span class="clip" title="${safe(value)}">${safe(value)}</span>` : '<span class="missing" aria-label="Not stated">—</span>';
  switch (key) {
    case 'title':
      return `<h3><a class="clip" href="${safe(urlFor({...state, job: job.id}))}" data-job="${safe(job.id)}" title="${safe(job.title)}">${safe(job.title)}</a></h3>`;
    case 'company': {
      if (!job.company) return employerMark('') + text('Employer not listed');
      return `<a class="employer-link" href="/compare?company=${encodeURIComponent(job.company)}"
        aria-label="Compare ${safe(job.company)}" title="Compare ${safe(job.company)}">
        ${employerMark(job.company)}<span class="clip">${safe(job.company)}</span>${icon('arrow')}</a>`;
    }
    case 'location': return text(job.location);
    case 'fit': {
      const fit = job.profile_fit || 'unavailable';
      const reason = job.match_reasons?.join(' · ') || 'Profile fit unavailable';
      return `<span class="profile-fit ${safe(fit)}" title="${safe(reason)}">${icon(({matches:'fit',review:'clock',outside:'close'})[fit] || 'file')}${safe(fitLabels[fit] || 'Unchecked')}</span>`;
    }
    case 'status':
      return `<span class="status-value ${safe(job.status)}" title="${safe(job.status_label)}">${safe(job.status_label.split(' · ')[0])}</span>`;
    case 'posted': return displayTime(job.posted_at, 'Posted');
    case 'detected': return displayTime(job.first_seen, 'Detected');
    case 'last': return displayTime(job.last_seen, 'Last seen');
    case 'skills': return text(job.skills.join(', '));
    case 'mode': return text(job.work_mode_label);
    case 'experience': return text(experienceText(job));
    case 'pay': return text(job.pay);
    case 'source': return text(job.source_label);
  }
}

function columnHeader(key) {
  const [label, , sort] = columnDefs[key];
  const order = effectiveSort() === sort ? effectiveDirection() : '';
  const arrow = order === 'asc' ? 'up' : 'down';
  const current = order ? ` aria-sort="${order === 'asc' ? 'ascending' : 'descending'}"` : '';
  return `<div role="columnheader"${current}>${sort ? `<button type="button" data-order="${sort}" title="Sort by ${label.toLowerCase()}">${label}${order ? icon(arrow) : ''}</button>` : label}</div>`;
}

function tableHTML(jobs) {
  const tracks = [...columns.map(key => columnDefs[key][1]), 'var(--cw-save,43px)'].join(' ');
  const rows = jobs.map(job => `<article class="record" role="row" data-id="${safe(job.id)}">
    ${columns.map(key => `<div class="cell col-${key}" role="cell" data-label="${columnDefs[key][0]}">${cells(job, key)}</div>`).join('')}
    <div role="cell" class="cell col-save">${bookmarkButton(job)}</div>
  </article>`).join('');
  return `<div class="records" role="table" aria-labelledby="results-title" style="--tracks:${tracks}">
      <div class="record-head" role="row">${columns.map(columnHeader).join('')}<div role="columnheader"><span class="sr-only">Saved</span>${icon('save')}</div></div>
      ${rows}
    </div>`;
}

function drawResults() {
  paintViewName();
  if (!listLoaded) return;
  const cards = $('#cards');
  const grid = cards.dataset.layout === 'grid';
  const scroll = $('.records');
  const x = scroll?.scrollLeft || 0;
  const y = scroll?.scrollTop || 0;
  cards.innerHTML = listJobs.length ? (grid ? listJobs.map(card).join('') : tableHTML(listJobs)) : emptyList();
  $('.records')?.scrollTo(x, y);
  paintScanButtons();
}

function safeToRefresh() {
  return !document.hidden && !state.job && !scanRunning && !bookmarkPending.size &&
    !$('#columns').open && !$('dialog[open]') && $('#cards').getAttribute('aria-busy') === 'false' &&
    !document.activeElement?.closest('input,select,#cards,#pager,#extra-filters,#active-filters') &&
    !window.getSelection()?.toString();
}

function autoRefresh() {
  if (!listRequest && safeToRefresh() && Date.now() - lastRead >= 59000) loadList({background: true});
}

function card(job) {
  const link = safe(urlFor({...state, job: job.id}));
  const posted = observationLabel(job.posted_at);
  const observed = observationLabel(job.first_seen);
  const date = [observed && 'Found ' + observed, posted && 'Posted ' + posted].filter(Boolean).join(' · ');
  const description = job.summary || job.description;
  return `<article class="card">
    ${employerMark(job.company)}
    <div class="card-main">
      <div>
        <h3><a href="${link}" data-job="${safe(job.id)}">${safe(job.title)}</a></h3>
        <p class="company">${safe(job.company || 'Employer not listed')}</p>
      </div>
      ${meta(job)}
      ${badges(job)}
      ${description ? `<p class="description">${safe(description)}</p>` : ''}
      ${skills(job.skills, 5)}
    </div>
    <div class="card-side">
      <div class="card-actions">
        ${bookmarkButton(job)}
        <a class="button" href="${link}" data-job="${safe(job.id)}" aria-label="View details for ${safe(job.title)}">Details ${icon('arrow')}</a>
      </div>
      <p class="job-source">${safe(job.source_label || 'Source unknown')}${date ? ` <span aria-hidden="true">·</span> ${safe(date)}` : ''}</p>
    </div>
  </article>`;
}

function emptyState(mark, heading, message, actions = '') {
  return `<div class="empty"><div class="empty-mark">${icon(mark)}</div><h3>${safe(heading)}</h3>
    <p>${safe(message)}</p>${actions ? `<div class="empty-actions">${actions}</div>` : ''}</div>`;
}

function emptyList() {
  const queryFiltered = state.q || Object.keys(filters).some(field => state[field]);
  if (state.preset && !queryFiltered) {
    return emptyState('compass', 'No captured jobs in this view', presets[state.preset][1],
      '<button type="button" class="button" data-reset>Browse all jobs</button>');
  }
  if (queryFiltered) {
    return emptyState('search', 'No matching jobs', 'Try a different search or clear your filters.',
      '<button type="button" class="button" data-reset>Clear search and filters</button>');
  }
  if (state.saved) {
    return emptyState('save', 'Your saved list is empty', 'Use the bookmark on a job to keep track of it here.',
      '<a href="/jobs?view=all" class="button dark" data-view="all">Browse all jobs</a>');
  }
  if (localCatalog && feedTotals.get('all') === 0) {
    return emptyState('compass', 'Start with jobs already open',
      'Check HackerRank, Observe.AI, Groww, G2 and Paytm. See your matches here and every opening in All jobs. This import sends no alerts or applications.',
      `<button class="button dark" type="button" data-first-visit>${icon('plus')}<span>Import existing jobs</span></button>
       <a href="/profile" class="button">Search preferences</a>`);
  }
  if (state.view === 'for_you') {
    return emptyState('compass', 'No jobs in your feed yet', 'Scan your sources for openings, or update the titles and locations in your search preferences.',
      `<button class="button dark" type="button" data-scan>${icon('refresh')}<span>Scan sources</span></button>
       <a href="/profile" class="button">Search preferences</a>
       <a href="/jobs/import" class="button">Import from Jobs in BLR</a>
       <a href="/jobs?view=all" class="button" data-view="all">Browse all jobs</a>`);
  }
  return emptyState('compass', 'No postings captured yet', 'A source scan collects openings from your configured job boards and feeds.',
    `<button class="button dark" type="button" data-scan>${icon('refresh')}<span>Scan sources</span></button>
     <a href="/jobs/import" class="button">Import from Jobs in BLR</a>
     <a href="/connections" class="button">Manage sources</a>`);
}

function paintPager(total) {
  const lastPage = Math.ceil(total / pageSize);
  const pager = $('#pager');
  pager.hidden = lastPage <= 1;
  pager.innerHTML = lastPage <= 1 ? '' : `
    ${state.page > 1 ? '<button class="button" type="button" data-page="-1">Previous</button>' : ''}
    <span>Page ${state.page} of ${lastPage}</span>
    ${state.page < lastPage ? '<button class="button" type="button" data-page="1">Next</button>' : ''}`;
}

async function loadList({focus = false, background = false} = {}) {
  listRequest?.abort();
  const request = new AbortController();
  listRequest = request;
  const params = new URLSearchParams({view: state.view, explain: true, limit: pageSize, offset: (state.page - 1) * pageSize});
  for (const field of ['q', ...Object.keys(filters), 'preset', 'sort', 'direction', 'saved']) {
    if (state[field]) params.set(field, state[field]);
  }
  const cards = $('#cards');
  if (!background) cards.setAttribute('aria-busy', 'true');
  if (!listLoaded) cards.innerHTML = '<p class="loading">Loading jobs…</p>';
  try {
    const {jobs, total, facets, catalog_total} = await getJSON(root + '?' + params, {signal: request.signal});
    if (request.signal.aborted) return;
    if (background && !safeToRefresh()) return;
    lastRead = Date.now();
    const when = new Date(lastRead).toLocaleTimeString('en-IN', {
      hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata'
    });
    $('#catalog-time').textContent = `Catalog checked ${when} IST · Refreshes every minute when idle`;
    const snapshot = JSON.stringify([jobs, total, facets, catalog_total]);
    if (background && listLoaded && lastSnapshot === snapshot) {
      for (const time of cards.querySelectorAll('time[data-kind]')) {
        time.outerHTML = displayTime(time.dateTime, time.dataset.kind);
      }
      return;
    }
    lastSnapshot = snapshot;
    if (state.page > 1 && jobs.length === 0) {
      setState({page: Math.max(1, Math.ceil(total / pageSize))}, {replace: true, focus});
      return;
    }
    currentFacets = facets || {};
    if (facets?.role_family?.length) {
      roleOptions = [['', 'All roles'], ...facets.role_family.map(({value, label}) => [value, label])];
    }
    // An empty personal feed does not mean a first visit.
    if (Number.isInteger(catalog_total)) feedTotals.set('all', catalog_total);
    if (!state.preset && !state.q && !Object.keys(filters).some(field => state[field])) feedTotals.set(feedKey(), total);
    paintControls();
    listJobs = jobs;
    if (state.job) paintJobPager();
    listLoaded = true;
    const orderedBy = document.activeElement?.dataset?.order;
    drawResults();
    if (orderedBy) cards.querySelector(`[data-order="${orderedBy}"]`)?.focus({preventScroll: true});
    if (background) $('#announcements').textContent = 'Updated the catalog.';
    $('#result-summary').textContent = total
      ? `${total.toLocaleString()} ${total === 1 ? 'posting' : 'postings'}`
      : '0 postings';
    paintPager(total);
    paintScanButtons();
    if (focus) {
      const returning = restoreJob && [...cards.querySelectorAll('[data-job]')].find(link => link.dataset.job === restoreJob);
      if (returning) returning.focus();
      else $('#results-title').focus();
      restoreJob = '';
    }
  } catch {
    if (request.signal.aborted) return;
    $('#catalog-time').textContent = 'Couldn’t refresh. Retry to check for changes.';
    if (background) {
      lastRead = Date.now();
      return;
    }
    listLoaded = false;
    listJobs = [];
    cards.innerHTML = emptyState('compass', 'Jobs couldn’t load', 'Try again or check your search preferences.',
      '<button type="button" class="button" data-retry>Try again</button><a href="/profile" class="button">Search preferences</a>');
    $('#result-summary').textContent = '';
    paintPager(0);
  } finally {
    if (listRequest === request) listRequest = null;
    if (!request.signal.aborted && !state.job) cards.setAttribute('aria-busy', 'false');
  }
}

function externalURL(value) {
  try {
    const url = new URL(value);
    return ['https:', 'http:'].includes(url.protocol) ? url.href : '';
  } catch {
    return '';
  }
}

/* JOB REVIEW */

function backLink() {
  return `<div class="detail-bar"><a class="detail-link" data-back href="${safe(urlFor({...state, job: ''}))}">${icon('back')} Back to ${state.saved ? 'saved jobs' : 'jobs'}</a>
    <div id="job-pager"></div>
    <button type="button" class="icon-button" data-back aria-label="Close job details" title="Close (Esc)">${icon('close')}</button></div>`;
}

function updateAgentNavigation(jobId) {
  const href = jobId ? '/agent?job=' + encodeURIComponent(jobId) : '/agent';
  for (const link of document.querySelectorAll('nav a[data-page="agent"]')) link.href = href;
}

function factsHTML(facts) {
  return '<dl>' + facts.filter(([, value]) => value).map(([label, value]) =>
    `<div><dt>${safe(label)}</dt><dd>${safe(value)}</dd></div>`
  ).join('') + '</dl>';
}

function detailHTML(job) {
  const original = externalURL(job.url);
  const hostname = original ? new URL(original).hostname : '';
  const resumeUrl = "/resume?job=" + encodeURIComponent(job.id);
  const workbench = /^\/workbench\?job_id=\d+#tailor$/.test(job.workbench_url || '') ? job.workbench_url : '';
  const sourceDate = observationLabel(job.source_date);
  const firstSeen = observationLabel(job.first_seen);
  const lastSeen = observationLabel(job.last_seen);
  const posted = observationLabel(job.posted_at);
  const sourceLabel = {
    updated: 'Source updated', 'posting estimate': 'Source estimate', 'source date': 'Source date',
  }[job.date_kind] || 'Source date';
  const details = [
    ['Role category', job.role_family_label], ['Location', job.location], ['Work mode', job.work_mode_label],
    ['Location eligibility', job.market_label], ['Minimum experience', experienceText(job)],
    ['Employment type', job.employment_type], ['Listed compensation', job.pay], ['Posting ID', job.posting_id],
    ['Requisition', job.requisition_id],
  ];
  const timing = [
    ['Employer posted', posted || 'Not provided'],
    [sourceLabel, sourceDate !== posted || job.date_kind !== 'published' ? sourceDate : ''],
    ['First detected', firstSeen || 'Unknown'], ['Last seen', lastSeen || 'Unknown'], ['Source', job.source_label],
  ];
  const history = [
    ['Source type', job.source_kind_label || sourceKinds[job.source_kind]], ['Posting link', hostname],
    ['Status', job.status_label],
    ['Review status', job.review_status], ['Publication date evidence', job.publication_date_basis],
  ];
  return `${backLink()}
    <header class="detail-top">
      <div class="detail-head">${employerMark(job.company)}<span>${safe(job.company || 'Employer not listed')}</span>
        ${job.company ? `<a class="compare-link" href="/compare?company=${encodeURIComponent(job.company)}">${icon('building')}Compare</a>` : ''}
        ${bookmarkButton(job, true)}
      </div>
      <h1 tabindex="-1">${safe(job.title)}</h1>
      ${meta(job)}
      ${job.status !== 'captured' || job.review_status === 'Needs review' ? badges(job, true) : ''}
      <div id="availability" role="status">${icon('clock')} Checking saved activity…</div>
      <nav class="detail-actions" aria-label="Opportunity actions">
        ${original ? `<a class="button dark posting-link" title="${safe(hostname)}" href="${safe(original)}" target="_blank" rel="noopener noreferrer">Open posting site${icon('external')}</a>` : ''}
        <a class="button" data-page="agent" href="/agent?job=${encodeURIComponent(job.id)}">Work on this job ${icon('arrow')}</a>
        <a class="button" href="${safe(resumeUrl)}">Prepare résumé ${icon('arrow')}</a>
      </nav>
      <p id="detail-feedback" role="status"></p>
    </header>
    ${reviewTabs()}
    <div class="detail-body" role="tabpanel" id="panel-overview" aria-labelledby="tab-overview" tabindex="0">
      <div id="review-summary"></div>
      <div>
        ${job.match_reasons?.length ? `<section><h2>How this fits your search</h2><ul>${job.match_reasons.map(reason => `<li>${safe(reason)}</li>`).join('')}</ul></section>` : ''}
        <section><h2>Timing and source</h2>${factsHTML(timing)}</section>
        <section aria-labelledby="about-job">
          <h2 id="about-job">${job.description_is_summary ? 'Captured summary' : 'Job description'}</h2>
          <p class="detail-description">${safe(job.description || 'No description was captured. Check the original posting for the role details.')}</p>
        </section>
        ${job.requirements && job.requirements !== job.description ? `<section><h2>Captured requirements</h2><p class="detail-description">${safe(job.requirements)}</p></section>` : ''}
        ${job.skills?.length ? `<section><h2>Skills mentioned</h2>${skills(job.skills, job.skills.length)}</section>` : ''}
      </div>
      <aside class="detail-aside" aria-label="Posting facts and history">
        <section><h2>At a glance</h2>${factsHTML(details)}
          ${job.experience_evidence ? `<p>${safe(job.experience_evidence)}</p>` : ''}
          ${job.eligibility_review ? `<p>${safe(job.eligibility_review)}</p>` : ''}
        </section>
        <section><h2>Source and history</h2>${factsHTML(history)}
          ${job.market_evidence?.length ? `<h3>Market evidence</h3><ul>${job.market_evidence.map(proof => {
            const url = externalURL(proof.url);
            return `<li>${url ? `<a href="${safe(url)}" target="_blank" rel="noopener noreferrer">${safe(proof.label)}</a>` : safe(proof.label)}</li>`;
          }).join('')}</ul>` : ''}
          ${job.identity_review ? `<p><strong>Identity needs review</strong> · ${safe(job.identity_review)}</p>` : ''}
          ${job.provenance?.length > 1 ? `<h3>Seen across sources</h3><ul>${job.provenance.map(p => {
            const url = externalURL(p.url);
            return `<li>${url ? `<a href="${safe(url)}" target="_blank" rel="noopener noreferrer">${safe(p.source)}</a>` : safe(p.source)} · ${safe(dateLabel(p.last_seen) || 'Date unavailable')}</li>`;
          }).join('')}</ul>` : ''}
        </section>
        ${workbench && !inactive.has(job.status) ? `<section><a href="${safe(workbench)}">Open model-assisted workbench</a></section>` : ''}
      </aside>
    </div>
    <div role="tabpanel" id="panel-evidence" aria-labelledby="tab-evidence" tabindex="0" hidden></div>
    <div role="tabpanel" id="panel-referral" aria-labelledby="tab-referral" tabindex="0" hidden></div>`;
}

async function loadDetail({focus = false} = {}) {
  detailRequest?.abort();
  const request = new AbortController();
  detailRequest = request;
  const detail = $('#detail');
  const id = state.job;
  detailJob = null;
  detail.setAttribute('aria-busy', 'true');
  detail.scrollTop = 0;
  detail.style.removeProperty('--tab-index');
  detail.style.removeProperty('--tab-offset');
  detail.innerHTML = backLink() + '<p class="loading">Loading job details…</p>';
  try {
    const {job} = await getJSON(root + '/' + encodeURIComponent(id), {signal: request.signal});
    if (request.signal.aborted) return;
    const listing = listJobs.find(candidate => candidate.id === id);
    detailJob = {...job, match_reasons: job.match_reasons?.length ? job.match_reasons : listing?.match_reasons};
    detail.innerHTML = detailHTML(detailJob);
    paintJobPager();
    loadReview(detailJob, request.signal);
    updateAgentNavigation(job.id);
    document.title = `${job.title} · RoleTrail`;
    if (focus) detail.querySelector('h1').focus({preventScroll: true});
  } catch (error) {
    if (request.signal.aborted) return;
    detail.innerHTML = backLink() + emptyState('briefcase',
      error.status === 404 ? 'Posting unavailable' : 'Job details couldn’t load',
      error.status === 404 ? 'This saved link no longer points to a listing in your catalog.' : 'Try opening the posting again.',
      error.status === 404 ? '' : '<button type="button" class="button" data-retry>Try again</button>');
    if (focus) detail.querySelector('[data-back]').focus({preventScroll: true});
  } finally {
    if (!request.signal.aborted) detail.setAttribute('aria-busy', 'false');
  }
}

function render(options = {}) {
  updateAgentNavigation();
  const detail = $('#detail');
  if (state.job) {
    clearTimeout(searchTimer);
    if (!listLoaded) {
      paintControls();
      loadList();
    }
    $('#cards').setAttribute('aria-busy', 'true');
    for (const row of document.querySelectorAll('.record')) row.classList.toggle('selected', row.dataset.id === state.job);
    detail.hidden = false;
    if (!detail.open) detail.showModal();
    loadDetail({focus: true});
  } else {
    if (detail.open) detail.close();
    detail.hidden = true;
    detailRequest?.abort();
    detail.replaceChildren();
    detailJob = null;
    document.title = 'Opportunities · RoleTrail';
    paintControls();
    loadList(options);
  }
}

function paintBookmarkButtons(id, saved) {
  const label = saved ? 'Remove from saved jobs' : 'Save job';
  for (const button of document.querySelectorAll('[data-bookmark]')) {
    if (button.dataset.bookmark !== id) continue;
    button.disabled = bookmarkPending.has(id);
    if (saved === undefined) continue;
    button.setAttribute('aria-pressed', String(saved));
    button.setAttribute('aria-label', label);
    button.title = label;
    if (button.closest('#detail')) button.innerHTML = icon('save') + (saved ? 'Saved' : 'Save job');
  }
}

async function updateBookmark(id, saved) {
  if (bookmarkPending.has(id)) return;
  const focused = document.activeElement?.dataset?.bookmark === id ? document.activeElement : null;
  bookmarkPending.add(id);
  paintBookmarkButtons(id);
  try {
    const {job} = await getJSON(root + '/' + encodeURIComponent(id) + '/bookmark', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({saved}),
    });
    const listing = listJobs.find(candidate => candidate.id === id);
    if (listing) listing.saved = job.saved;
    lastSnapshot = '';
    if (detailJob?.id === id) detailJob.saved = job.saved;
    paintBookmarkButtons(id, job.saved);
    $('#announcements').textContent = job.saved ? 'Job saved.' : 'Job removed from saved jobs.';
    if (state.job === id && $('#detail-feedback')) $('#detail-feedback').textContent = '';
    if (feedTotals.has('saved')) {
      feedTotals.set('saved', Math.max(0, feedTotals.get('saved') + (job.saved ? 1 : -1)));
      paintFeedTotals();
    }
    if (!state.job && state.saved && !job.saved) loadList({focus: true});
  } catch {
    const message = 'The bookmark couldn’t be updated. Try again.';
    $('#announcements').textContent = message;
    if (state.job === id && $('#detail-feedback')) $('#detail-feedback').textContent = message;
    else $('#scan-status').textContent = message;
  } finally {
    bookmarkPending.delete(id);
    paintBookmarkButtons(id);
    if (focused?.isConnected && document.activeElement === document.body) focused.focus({preventScroll:true});
  }
}

function paintScanButtons() {
  for (const button of document.querySelectorAll('[data-scan]')) {
    button.disabled = scanRunning;
    button.querySelector('span').textContent = scanRunning ? 'Scanning sources…' : 'Scan sources';
  }
  for (const button of document.querySelectorAll('[data-first-visit]')) {
    button.disabled = scanRunning;
    button.querySelector('span').textContent = scanRunning ? 'Checking boards…' : 'Import existing jobs';
  }
}

async function importExistingJobs() {
  if (scanRunning || !localCatalog) return;
  scanRunning = true;
  paintScanButtons();
  const status = $('#scan-status');
  status.textContent = 'Checking five employer boards. You can keep browsing while they load.';
  try {
    const result = await getJSON('/api/catalog/first-visit', {
      method: 'POST', headers: {'X-RoleTrail': 'local'},
    });
    if (!result.successful) {
      status.textContent = 'None of the five boards responded with a complete list. Check your connection and retry later.';
      return;
    }
    const missed = result.unavailable.length ? ' Couldn’t check ' + result.unavailable.join(', ') + '.' : '';
    status.textContent = `Added ${result.new} ${result.new === 1 ? 'job' : 'jobs'} from ${result.successful} of 5 boards. No alerts sent.${missed}`;
    feedTotals.clear();
    if (!state.job) await loadList({focus: true});
  } catch (error) {
    status.textContent = error.status === 409 ? 'A scan is already running. Refresh the job list in a moment.'
      : 'Import interrupted. Check search preferences and local storage, then retry.';
  } finally {
    scanRunning = false;
    paintScanButtons();
  }
}

async function monitorScan(task) {
  while (task.state === 'running') {
    await new Promise(resolve => setTimeout(resolve, 1000));
    task = await getJSON('/api/task/find');
  }
  feedTotals.clear();
  paintFeedTotals();
  if (!state.job) loadList();
  if (task.state === 'error') {
    $('#scan-status').textContent = 'The source scan failed. Check your connections and try again.';
  } else if (task.state === 'done') {
    const {scans} = await getJSON('/api/brief').catch(() => ({}));
    if (scans?.latest?.scan_state === 'failed') {
      $('#scan-status').textContent = 'The scan couldn’t reach your sources. Check your connections.';
      return;
    }
    const count = task.new || 0;
    const coverage = scans?.latest?.scan_state === 'partial' ? ' with partial coverage' : '';
    $('#scan-status').textContent = `Scan finished${coverage}. ${count} new ${count === 1 ? 'posting' : 'postings'} captured.`;
  } else {
    $('#scan-status').textContent = 'No scan is running in this session. Check Home for the latest scan status.';
  }
}

async function scanSources(start = true, current) {
  if (scanRunning) return;
  scanRunning = true;
  paintScanButtons();
  $('#scan-status').textContent = 'Checking configured sources…';
  try {
    if (start) {
      try {
        await getJSON('/api/find', {method: 'POST'});
      } catch (error) {
        if (error.status !== 409) throw error;
      }
    }
    await monitorScan(current || await getJSON('/api/task/find'));
  } catch {
    $('#scan-status').textContent = 'Couldn’t check the source scan. Try again.';
  } finally {
    scanRunning = false;
    paintScanButtons();
  }
}

function applySearch(query) {
  clearTimeout(searchTimer);
  if (state.job) {
    setState({q: query.trim(), page: 1, job: ''}, {preserveInput: true});
    return;
  }
  setState({q: query.trim(), page: 1}, {replace: true, preserveInput: true});
}

$('#query').addEventListener('input', event => {
  clearTimeout(searchTimer);
  const query = event.target.value;
  searchTimer = setTimeout(() => applySearch(query), 210);
});
$('#search-form').addEventListener('submit', event => {
  event.preventDefault();
  applySearch($('#query').value);
});
$('#filters-toggle').addEventListener('click', () => showFilters($('#extra-filters').hidden));
$('#refresh-list').addEventListener('click', () => loadList());
$('#detail').addEventListener('cancel', event => {
  event.preventDefault();
  $('#detail [data-back]')?.click();
});
$('#detail').addEventListener('click', event => {
  if (event.target === $('#detail') && event.clientX < $('#detail').getBoundingClientRect().left) {
    $('#detail [data-back]')?.click();
  }
});
$('#cards').addEventListener('click', event => {
  if (!event.target.closest('a,button') && !window.getSelection()?.toString()) {
    event.target.closest('article')?.querySelector('h3 a')?.click();
  }
});
document.addEventListener('change', event => {
  const field = event.target.dataset.select;
  if (field === 'sort') {
    const [sort, reverse] = event.target.value.split(':');
    const direction = reverse ? (defaultDirection(sort) === 'asc' ? 'desc' : 'asc') : '';
    setState({sort, direction, page: 1});
  } else if (field && Object.hasOwn(filters, field)) {
    setState({[field]: event.target.value, page: 1});
  }
});
document.addEventListener('click', event => {
  const action = event.target.closest('button, a');
  if (!action) return;
  if (action.tagName === 'A' && (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey)) return;
  const data = action.dataset;
  if (!action.closest('.workspace') && !data.feedNav) return;
  if (data.order) {
    const sort = data.order;
    const direction = sort === effectiveSort() ? (effectiveDirection() === 'asc' ? 'desc' : 'asc') : '';
    setState({sort, direction, page: 1});
  } else if (data.preset) {
    clearTimeout(searchTimer);
    setState({...clearFilters, preset: data.preset, view: 'all', saved: false, sort: '', page: 1});
  } else if (data.layout) {
    syncLayout(data.layout);
    savePreference(layoutKey, data.layout);
    drawResults();
  } else if (data.feedNav) {
    event.preventDefault();
    clearTimeout(searchTimer);
    const saved = data.feedNav === 'saved';
    setState({preset: '', job: '', view: saved ? 'all' : data.feedNav, saved, q: '', page: 1, sort: '',
      role_family: '', experience: '', work_mode: '', location: ''});
  } else if (data.job) {
    event.preventDefault();
    if ($('#query').value.trim() !== state.q) applySearch($('#query').value);
    else clearTimeout(searchTimer);
    restoreJob = data.job;
    setState({job: data.job}, {focus: true});
  } else if ('back' in data) {
    event.preventDefault();
    restoreJob = state.job;
    if (history.state?.fromCatalog) history.back();
    else setState({job: ''}, {replace: true, focus: true});
  } else if (data.bookmark) {
    updateBookmark(data.bookmark, action.getAttribute('aria-pressed') !== 'true');
  } else if (data.view) {
    event.preventDefault();
    setState({preset: '', view: data.view, saved: false, sort: '', page: 1});
  } else if (data.field === 'view') {
    const role = data.value === 'for_you' && !['software', 'backend', 'ai_ml', 'agentic_ai'].includes(state.role_family)
      ? '' : state.role_family;
    setState({preset: '', view: data.value, role_family: role, saved: false, sort: '', page: 1});
  } else if (data.field === 'saved') {
    const saved = !state.saved;
    setState({preset: '', saved, view: saved ? 'all' : 'for_you', role_family: '', sort: '', page: 1});
  } else if (data.field) {
    setState({[data.field]: data.value, page: 1});
  } else if ('resetExtra' in data) {
    setState({role_family: '', experience: '', work_mode: '', location: '', page: 1});
  } else if (data.removeFilter) {
    if (data.removeFilter === 'q') clearTimeout(searchTimer);
    setState({[data.removeFilter]: '', page: 1});
    $('#results-title').focus();
  } else if ('reset' in data) {
    clearTimeout(searchTimer);
    setState({...clearFilters, page: 1});
  } else if ('retry' in data) {
    render({focus: true});
  } else if ('firstVisit' in data) {
    importExistingJobs();
  } else if ('scan' in data) {
    scanSources();
  } else if (action.tagName === 'BUTTON' && data.page) {
    setState({page: state.page + Number(data.page)}, {focus: true});
  }
});
window.addEventListener('popstate', () => {
  clearTimeout(searchTimer);
  const previous = state;
  state = readState();
  $('#query').value = state.q;
  if (previous.job && !state.job) restoreJob = previous.job;
  render({focus: Boolean(previous.job || state.job)});
});

controls();
$('#query').value = state.q;
$('#results-title').tabIndex = -1;
render();
getJSON('/api/task/find').then(task => {
  if (task.state === 'running') scanSources(false, task);
}).catch(() => {});
setInterval(autoRefresh, 15000);
document.addEventListener('visibilitychange', autoRefresh);
})();
