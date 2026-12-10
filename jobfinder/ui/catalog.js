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
const sorts = ['relevance', 'newest', 'title'];
const inactive = new Set(['closed', 'expired', 'archived', 'withdrawn']);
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
const compactWorkspace = matchMedia('(max-width: 850px)');

function safe(value) {
  const escapes = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
  return String(value ?? '').replace(/[&<>"']/g, character => escapes[character]);
}

function icon(name) {
  return `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
}

function readState() {
  const params = new URLSearchParams(location.search);
  const saved = params.get('saved') === 'true';
  const view = params.get('view') === 'all' || saved ? 'all' : 'for_you';
  const query = {
    view, saved, q: (params.get('q') || '').slice(0, 150),
    sort: sorts.includes(params.get('sort')) ? params.get('sort') : '',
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
  for (const field of ['q', ...Object.keys(filters), 'sort', 'job']) {
    if (query[field]) params.set(field, query[field]);
  }
  if (query.page > 1) params.set('page', query.page);
  return '/jobs' + (params.size ? '?' + params.toString() : '');
}

function setState(changes, {replace = false, focus = false, preserveInput = false} = {}) {
  const query = {...state, ...changes};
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
  paintWorkspaceSize();
  compactWorkspace.addEventListener('change', paintWorkspaceSize);
  syncTheme(readPreference('roletrail-theme') === 'dark' ? 'dark' : 'light');
  syncLayout(readPreference('roletrail-results-layout') === 'grid' ? 'grid' : 'list');
  if (/Mac|iPhone|iPad/.test(navigator.platform)) $('.search kbd').textContent = '⌘ K';
}

function readPreference(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function savePreference(key, value) {
  try { localStorage.setItem(key, value); } catch { /* Storage may be unavailable. */ }
}

function syncTheme(theme) {
  const dark = theme === 'dark';
  document.documentElement.dataset.theme = theme;
  const button = $('#theme-toggle');
  button.innerHTML = icon(dark ? 'sun' : 'moon');
  button.setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
  button.title = button.getAttribute('aria-label');
  $('meta[name="theme-color"]').content = dark ? '#15181e' : '#fafafa';
}

function syncLayout(layout) {
  $('#cards').dataset.layout = layout;
  for (const button of document.querySelectorAll('.layout-toggle [data-layout]')) {
    button.setAttribute('aria-pressed', String(button.dataset.layout === layout));
  }
}

function showFilters(open) {
  $('#extra-filters').hidden = !open;
  $('#filters-toggle').setAttribute('aria-expanded', String(open));
}

function paintWorkspaceSize() {
  showFilters(!compactWorkspace.matches);
  const sort = $('.sort');
  if (compactWorkspace.matches) $('.result-tools').append(sort);
  else $('.desktop-tools').prepend(sort);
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
    const pressed = field === 'view' ? !state.saved && state.view === value : String(state[field]) === value;
    button.setAttribute('aria-pressed', String(pressed));
  }
  for (const link of document.querySelectorAll('[data-feed-nav]')) {
    if (link.dataset.feedNav === feedKey()) link.setAttribute('aria-current', 'true');
    else link.removeAttribute('aria-current');
  }
  $('#sort').value = state.sort || (state.view === 'all' ? 'newest' : 'relevance');
  for (const select of document.querySelectorAll('.select-control select')) {
    select.previousElementSibling.textContent = select.selectedOptions[0]?.textContent || '';
  }
  const count = Object.keys(filters).filter(field => state[field]).length;
  $('#filter-count').hidden = count === 0;
  $('#filter-count').textContent = count;
  $('#results-title').textContent = state.saved ? 'Saved jobs' : 'Openings';
  $('#feed-description').textContent = state.saved ? 'Jobs you’ve bookmarked.'
    : inPersonalFeed ? 'Openings that match your search preferences.' : 'Openings from all configured sources.';
  if (!state.job) paintActiveFilters();
  paintFeedTotals();
}

function dateLabel(value) {
  if (!value) return '';
  const raw = /^\d{4}-\d\d-\d\d$/.test(value) ? value + 'T00:00:00Z' : value;
  const date = new Date(raw);
  if (Number.isNaN(+date)) return '';
  return new Intl.DateTimeFormat(undefined, {month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'}).format(date);
}

function employerMark(company) {
  const words = (company || '').match(/[\p{L}\p{N}]+/gu) || [];
  const initials = words.length > 1 ? words[0][0] + words[1][0] : Array.from(words[0] || '•').slice(0, 2).join('');
  const tone = Array.from(company || '').reduce((sum, char) => sum + char.codePointAt(0), 0) % 4;
  return `<span class="employer-mark tone-${tone}" aria-hidden="true">${safe(initials.toLocaleUpperCase())}</span>`;
}

function skills(items, limit) {
  if (!items?.length) return '';
  return `<div class="skills">${items.slice(0, limit).map(skill => `<span class="skill">${safe(skill)}</span>`).join('')}</div>`;
}

function experienceText(job) {
  const minimum = (job.experience_evidence || '').match(/^At least (\d+(?:\.\d+)?) years stated$/);
  if (minimum) return minimum[1] + (minimum[1] === '1' ? '+ yr' : '+ yrs');
  return 'Experience unclear';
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

function card(job) {
  const link = safe(urlFor({...state, job: job.id}));
  const posted = dateLabel(job.posted_at);
  const observed = dateLabel(job.first_seen);
  const date = posted ? 'Posted ' + posted : observed ? 'Found ' + observed : '';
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
  if (queryFiltered) {
    return emptyState('search', 'No matching jobs', 'Try a different search or clear your filters.',
      '<button type="button" class="button" data-reset>Clear search and filters</button>');
  }
  if (state.saved) {
    return emptyState('save', 'Your saved list is empty', 'Use the bookmark on a job card to keep track of it here.',
      '<a href="/jobs?view=all" class="button dark" data-view="all">Browse all jobs</a>');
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

async function loadList({focus = false} = {}) {
  listRequest?.abort();
  const request = new AbortController();
  listRequest = request;
  const params = new URLSearchParams({view: state.view, limit: pageSize, offset: (state.page - 1) * pageSize});
  for (const field of ['q', ...Object.keys(filters), 'sort', 'saved']) {
    if (state[field]) params.set(field, state[field]);
  }
  const cards = $('#cards');
  cards.setAttribute('aria-busy', 'true');
  if (!listJobs.length) cards.innerHTML = '<p class="loading">Loading jobs…</p>';
  try {
    const {jobs, total, facets} = await getJSON(root + '?' + params, {signal: request.signal});
    if (request.signal.aborted) return;
    if (state.page > 1 && jobs.length === 0) {
      setState({page: Math.max(1, Math.ceil(total / pageSize))}, {replace: true, focus});
      return;
    }
    currentFacets = facets || {};
    if (facets?.role_family?.length) {
      roleOptions = [['', 'All roles'], ...facets.role_family.map(({value, label}) => [value, label])];
    }
    if (!state.q && !Object.keys(filters).some(field => state[field])) feedTotals.set(feedKey(), total);
    paintControls();
    listJobs = jobs;
    cards.innerHTML = jobs.length ? jobs.map(card).join('') : emptyList();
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
    listJobs = [];
    cards.innerHTML = emptyState('compass', 'Jobs couldn’t load', 'Try again or check your search preferences.',
      '<button type="button" class="button" data-retry>Try again</button><a href="/profile" class="button">Search preferences</a>');
    $('#result-summary').textContent = '';
    paintPager(0);
  } finally {
    if (!request.signal.aborted) cards.setAttribute('aria-busy', 'false');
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

function backLink() {
  return `<a class="detail-link" data-back href="${safe(urlFor({...state, job: ''}))}">${icon('back')} Back to ${state.saved ? 'saved jobs' : 'jobs'}</a>`;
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
  const sourceDate = dateLabel(job.source_date);
  const firstSeen = dateLabel(job.first_seen);
  const lastSeen = dateLabel(job.last_seen);
  const posted = dateLabel(job.posted_at);
  const sourceLabel = {
    updated: 'Source updated', 'posting estimate': 'Source estimate', 'source date': 'Source date',
  }[job.date_kind] || 'Source date';
  const details = [
    ['Role category', job.role_family_label], ['Location', job.location], ['Work mode', job.work_mode_label],
    ['Location eligibility', job.market_label], ['Minimum experience', experienceText(job)],
    ['Employment type', job.employment_type], ['Listed compensation', job.pay], ['Posting ID', job.posting_id],
  ];
  const history = [
    ['Source', job.source_label], ['Source type', job.source_kind_label || sourceKinds[job.source_kind]], ['Posting link', hostname], ['Published', posted],
    [sourceLabel, sourceDate !== posted || job.date_kind !== 'published' ? sourceDate : ''],
    ['First observed', firstSeen], ['Last observed', lastSeen], ['Status', job.status_label],
    ['Review status', job.review_status], ['Publication date evidence', job.publication_date_basis],
  ];
  return `${backLink()}
    <header class="detail-top">
      <div class="detail-head">${employerMark(job.company)}<span>${safe(job.company || 'Employer not listed')}</span></div>
      <h1 tabindex="-1">${safe(job.title)}</h1>
      ${meta(job)}
      ${badges(job, true)}
      <div class="detail-actions">
        ${original ? `<a class="button dark posting-link" href="${safe(original)}" target="_blank" rel="noopener noreferrer"><span>Open posting site <small>${safe(hostname)}</small></span>${icon('external')}</a>` : ''}
        <a class="button" href="/agent?job=${encodeURIComponent(job.id)}">Work on this job ${icon('arrow')}</a>
        <a class="button" href="${safe(resumeUrl)}">Prepare résumé ${icon('arrow')}</a>
        ${bookmarkButton(job, true)}
      </div>
    </header>
    <div class="detail-body">
      <div>
        ${job.match_reasons?.length ? `<section><h2>How this fits your search</h2><ul>${job.match_reasons.map(reason => `<li>${safe(reason)}</li>`).join('')}</ul></section>` : ''}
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
          ${job.identity_review ? `<p><strong>Identity needs review</strong> · ${safe(job.identity_review)}</p>` : ''}
          ${job.provenance?.length > 1 ? `<h3>Seen across sources</h3><ul>${job.provenance.map(p => {
            const url = externalURL(p.url);
            return `<li>${url ? `<a href="${safe(url)}" target="_blank" rel="noopener noreferrer">${safe(p.source)}</a>` : safe(p.source)} · ${safe(dateLabel(p.last_seen) || 'Date unavailable')}</li>`;
          }).join('')}</ul>` : ''}
        </section>
        ${workbench && !inactive.has(job.status) ? `<section><a href="${safe(workbench)}">Open model-assisted workbench</a></section>` : ''}
      </aside>
    </div>`;
}

async function loadDetail({focus = false} = {}) {
  detailRequest?.abort();
  const request = new AbortController();
  detailRequest = request;
  const detail = $('#detail');
  const id = state.job;
  detailJob = null;
  detail.setAttribute('aria-busy', 'true');
  detail.innerHTML = backLink() + '<p class="loading">Loading job details…</p>';
  try {
    const {job} = await getJSON(root + '/' + encodeURIComponent(id), {signal: request.signal});
    if (request.signal.aborted) return;
    const listing = listJobs.find(candidate => candidate.id === id);
    detailJob = {...job, match_reasons: job.match_reasons?.length ? job.match_reasons : listing?.match_reasons};
    detail.innerHTML = detailHTML(detailJob);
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

function render(options) {
  updateAgentNavigation();
  $('#browse').hidden = Boolean(state.job);
  $('#detail').hidden = !state.job;
  if (state.job) {
    clearTimeout(searchTimer);
    listRequest?.abort();
    if (options?.focus) window.scrollTo(0, 0);
    loadDetail(options);
  } else {
    detailRequest?.abort();
    document.title = 'Discover jobs · RoleTrail';
    currentFacets = {};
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
  bookmarkPending.add(id);
  paintBookmarkButtons(id);
  try {
    const {job} = await getJSON(root + '/' + encodeURIComponent(id) + '/bookmark', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({saved}),
    });
    const listing = listJobs.find(candidate => candidate.id === id);
    if (listing) listing.saved = job.saved;
    if (detailJob?.id === id) detailJob.saved = job.saved;
    paintBookmarkButtons(id, job.saved);
    $('#announcements').textContent = job.saved ? 'Job saved.' : 'Job removed from saved jobs.';
    if (feedTotals.has('saved')) {
      feedTotals.set('saved', Math.max(0, feedTotals.get('saved') + (job.saved ? 1 : -1)));
      paintFeedTotals();
    }
    if (!state.job && state.saved && !job.saved) loadList({focus: true});
  } catch {
    const message = 'The bookmark couldn’t be updated. Try again.';
    $('#announcements').textContent = message;
    $('#scan-status').textContent = message;
  } finally {
    bookmarkPending.delete(id);
    paintBookmarkButtons(id);
  }
}

function paintScanButtons() {
  for (const button of document.querySelectorAll('[data-scan]')) {
    button.disabled = scanRunning;
    button.querySelector('span').textContent = scanRunning ? 'Scanning sources…' : 'Scan sources';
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
document.addEventListener('keydown', event => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    $('#query').focus();
  }
});
window.addEventListener('storage', event => {
  if (event.key === 'roletrail-theme') syncTheme(event.newValue === 'dark' ? 'dark' : 'light');
});
document.addEventListener('change', event => {
  const field = event.target.dataset.select;
  if (field) setState({[field]: event.target.value, page: 1});
});
document.addEventListener('click', event => {
  const action = event.target.closest('button, a');
  if (!action) return;
  if (action.tagName === 'A' && (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey)) return;
  const data = action.dataset;
  if (action.id === 'theme-toggle') {
    const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    syncTheme(theme);
    savePreference('roletrail-theme', theme);
  } else if (data.layout) {
    syncLayout(data.layout);
    savePreference('roletrail-results-layout', data.layout);
  } else if (data.feedNav) {
    event.preventDefault();
    clearTimeout(searchTimer);
    const saved = data.feedNav === 'saved';
    setState({job: '', view: saved ? 'all' : data.feedNav, saved, q: '', page: 1, sort: '',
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
    setState({view: data.view, saved: false, sort: '', page: 1});
  } else if (data.field === 'view') {
    const role = data.value === 'for_you' && !['software', 'backend', 'ai_ml', 'agentic_ai'].includes(state.role_family)
      ? '' : state.role_family;
    setState({view: data.value, role_family: role, saved: false, sort: '', page: 1});
  } else if (data.field === 'saved') {
    const saved = !state.saved;
    setState({saved, view: saved ? 'all' : 'for_you', role_family: '', sort: '', page: 1});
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
    setState({q: '', role_family: '', experience: '', work_mode: '', location: '', page: 1});
  } else if ('retry' in data) {
    render({focus: true});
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
