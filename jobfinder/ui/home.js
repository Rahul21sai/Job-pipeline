const $ = selector => document.querySelector(selector);
const arrows = name => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const number = new Intl.NumberFormat();
const safe = text => String(text ?? '').replace(/[&<>"']/g, char =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[char]);
const plural = (count, singular, multiple = singular + 's') =>
  `${number.format(count)} ${count === 1 ? singular : multiple}`;
const localLink = (url, fallback) =>
  typeof url === 'string' && /^\/(?!\/)[^\\\s]*$/.test(url) ? url : fallback;

function publicLink(value) {
  try {
    const url = new URL(value);
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password
      ? url.href : '';
  } catch {
    return '';
  }
}

async function getJSON(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = new Error('Request failed');
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function displayDate(value, options) {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : new Intl.DateTimeFormat(undefined, options).format(date);
}

let snapshot;
let activeFilter = 'all';
let roleLimit = 6;
let importLimit = 3;
const catalogUrl = '/api/catalog/jobs?view=for_you&limit=100';

let scanReady = false;
let scanRunning = false;

function setText(selector, value) {
  $(selector).textContent = value;
}

function activateRoles(filter) {
  selectFilter(filter);
  $('#roles').focus({preventScroll: true});
  $('#roles').scrollIntoView({block: 'start'});
}

function selectFilter(filter) {
  activeFilter = filter;
  roleLimit = 6;
  document.querySelectorAll('[data-filter]').forEach(button => {
    button.setAttribute('aria-pressed', button.dataset.filter === filter);
  });
  paintRoles();
}

function dueQueues(data) {
  const application = data.pipeline.due;
  const outreach = data.summary.followups - application;
  return {
    application, outreach,
    url: outreach ? application ? '#next-steps' : '/outreach' : '/tracker?view=due',
  };
}

function firstVisit(data) {
  const {summary, pipeline, scans} = data;
  return !data.overview?.research?.pending && !scans.latest && !summary.newly_observed && !summary.priorities && !summary.checked_openings
    && !data.catalog?.jobs.length && !summary.research_leads && !summary.followups && !pipeline.prepared && !pipeline.sent;
}

function paintBrief(data) {
  const counts = data.summary;
  const gettingStarted = data.profileConfigured === false && firstVisit(data);
  let title, description, label, url, filter;
  if (gettingStarted) {
    title = 'Set up your search';
    description = 'Choose the job titles and locations you want to see. Then run a source scan to find openings.';
    label = 'Set search preferences';
    url = '/profile';
  } else if (counts.followups) {
    title = `${plural(counts.followups, 'follow-up')} due`;
    description = 'Review the applications or outreach records that are due for a check-in.';
    label = 'Open follow-ups';
    url = dueQueues(data).url;
  } else if (counts.apply) {
    title = counts.apply === 1 ? 'One role ready to review'
      : `${number.format(counts.apply)} roles ready to review`;
    description = 'Check the employer’s posting and see how each role matches your experience.';
    label = 'Review eligible roles';
    url = '#roles';
    filter = 'apply';
  } else if (counts.verify) {
    title = counts.verify === 1 ? 'One role needs a closer look'
      : `${number.format(counts.verify)} roles need a closer look`;
    description = 'Open the screening notes and check the missing details on the employer’s posting.';
    label = 'Review openings';
    url = '#roles';
    filter = 'verify';
  } else if (!data.overview?.history_unavailable && data.overview?.research?.pending) {
    title = 'Check incoming links';
    description = 'Confirm the employer and role before adding a posting to your job list.';
    label = 'Review leads';
    url = '/leads#signals';
  } else if (data.catalog?.jobs.length) {
    title = 'Review your job matches';
    description = 'Check the posting details before adding a role to your shortlist.';
    label = 'See priority matches';
    url = '#roles';
  } else if (counts.checked_openings) {
    title = 'Revisit imported openings';
    description = 'These snapshots preserve earlier checks. Open the employer postings to confirm availability.';
    label = 'Review imported openings';
    url = '#imported-openings';
  } else if (!data.scans.latest) {
    title = 'Run your first source scan';
    description = 'Check employer boards and configured sources for openings. Scan coverage will appear here.';
    label = 'Run a scan';
  } else if (data.scans.status === 'running' && !data.scans.interrupted) {
    title = 'Source scan in progress';
    description = 'Coverage and discovery counts update when the scan finishes.';
    label = 'View source coverage';
    url = '#source-health';
  } else if (!data.scans.last_success && !data.scans.latest.successful) {
    title = 'Check your job sources';
    description = 'A successful scan is still needed. See source coverage for the latest attempt.';
    label = 'View source coverage';
    url = '#source-health';
  } else if (data.scans.stale) {
    title = 'Check for newer openings';
    description = 'Run a scan to refresh the saved jobs and see which postings RoleTrail finds today.';
    label = 'Run a scan';
  } else {
    title = 'No roles in your shortlist';
    description = 'Browse the saved postings to review other openings.';
    label = 'Browse saved jobs';
    url = '/jobs?view=all';
  }
  setText('#brief-title', title);
  setText('#brief-description', description);
  const action = $('#brief-action');
  const link = $('#brief-link');
  action.hidden = Boolean(url);
  link.hidden = !url;
  if (url) {
    link.href = url;
    link.dataset.roleFilter = filter || '';
    link.innerHTML = `${label} ${arrows('arrow')}`;
  } else {
    action.innerHTML = `${label} ${arrows('arrow')}`;
  }
}

function nextItem(title, caption, url, icon, tint, filter = '') {
  const control = url ? 'a' : 'button';
  const attributes = url ? `href="${safe(url)}" data-role-filter="${filter}"` : 'type="button" data-start-scan';
  return `<${control} class="next-item" ${attributes}>
    <span class="metric-icon ${tint}">${arrows(icon)}</span>
    <span class="next-copy"><strong>${safe(title)}</strong><small>${safe(caption)}</small></span>
    ${arrows('arrow')}
  </${control}>`;
}

function followupLink(url) {
  const link = localLink(url, '/tracker?view=due');
  return link.startsWith('/tracker?id=') && !link.includes('#') ? link + '#record' : link;
}

function paintNext(data) {
  const counts = data.summary;
  if (firstVisit(data)) {
    const firstAction = data.profileConfigured === false
      ? nextItem('Scan employer boards', 'Check employer boards and configured sources', null, 'refresh', 'lime')
      : nextItem(data.profileConfigured ? 'Edit search preferences' : 'Set search preferences',
        'Choose target titles and locations', '/profile', 'settings', 'sage');
    const actions = [firstAction,
      nextItem('Import a research ZIP', 'Bring in a saved shortlist or company list', '/leads#import-pack', 'research', 'blue')];
    $('#next-list').innerHTML = actions.join('');
    return;
  }
  const queues = dueQueues(data);
  const actions = queues.application && queues.outreach ? [
    nextItem('Application follow-ups', plural(queues.application, 'record') + ' due',
      '/tracker?view=due', 'clock', 'sand'),
    nextItem('Outreach follow-ups', plural(queues.outreach, 'record') + ' due',
      '/outreach', 'outreach', 'blue'),
  ] : (data.followups || []).slice(0, 2).map(followup =>
    nextItem(`Follow up with ${followup.company}`, followup.role, followupLink(followup.url), 'clock', 'sand'));
  if (counts.apply) {
    actions.push(nextItem('Review eligible roles', plural(counts.apply, 'match'), '#roles', 'match', 'lime', 'apply'));
  } else if (counts.verify) {
    actions.push(nextItem('Verify role requirements', plural(counts.verify, 'opening'), '#roles', 'search', 'sand', 'verify'));
  }
  if (!counts.apply && !counts.verify && data.catalog?.jobs.length) {
    actions.push(nextItem('Review saved jobs', 'Open your bookmarked postings',
      '/jobs?view=all&saved=true', 'save', 'sage'));
  }
  if (counts.checked_openings) {
    actions.push(nextItem('Recheck imported openings', plural(counts.checked_openings, 'snapshot'),
      '#imported-openings', 'research', 'blue'));
  }
  if (!actions.length) {
    actions.push(nextItem('Check source coverage', 'See the latest discovery run', '#source-health', 'source', 'sage'));
  }
  actions.push(nextItem('Check company leads', counts.research_leads
    ? plural(counts.research_leads, 'research lead') : 'Open the research inbox', '/leads', 'research', 'sage'));
  actions.push(counts.research_leads
    ? nextItem('Prepare a résumé', 'Choose a job and review your evidence', '/resume', 'file', 'blue')
    : nextItem('Import a research ZIP', 'Preview companies and openings', '/leads#import-pack', 'file', 'blue'));
  $('#next-list').innerHTML = actions.slice(0, 3).join('');
}

function paintMetrics(data) {
  const counts = data.summary;
  setText('#metric-new', number.format(counts.newly_observed));
  setText('#metric-matches', number.format(counts.apply));
  setText('#metric-sent', number.format(data.pipeline.sent));
  setText('#metric-due', number.format(counts.followups));
  $('#due-metric').href = dueQueues(data).url;
  // A new inbox may have reviewable links long before the first board scan.
  const matches = data.catalog?.total || counts.priorities;
  $('#matches-activity').hidden = !matches;
  if (matches) setText('#metric-shortlist', number.format(matches));
  $('#metric-new').parentElement.hidden = !counts.newly_observed && !data.scans.last_success;
  $('#eligible-metric').hidden = !counts.apply;
  $('#metric-sent').parentElement.hidden = !data.pipeline.sent;
  $('#due-metric').hidden = !counts.followups;
  $('.activity').hidden = !$('.activity a:not([hidden])');
  $('#dashboard-summary').hidden = !$('.activity').hidden;
  for (const name of ['all', 'apply', 'verify']) {
    const count = name === 'all' ? data.roles.length
      : data.roles.filter(role => role.recommendation === name).length;
    setText(`#count-${name}`, number.format(count));
  }
}

function roleOptions(data) {
  if (!data.catalog?.jobs.length) return data.priorities;
  const priorities = new Map(data.priorities.map(role => [String(role.id), role]));
  const matched = new Set();
  const feed = data.catalog.jobs.map(job => {
    const jobId = job.workbench_url?.match(/[?&]job_id=(\d+)/)?.[1];
    const priority = priorities.get(jobId);
    if (priority) matched.add(jobId);
    const recommendation = priority?.recommendation || (job.review_status === 'Needs review' ? 'verify' : '');
    return {...job, recommendation, catalog: true};
  });
  return [...feed, ...data.priorities.filter(role => !matched.has(String(role.id)))];
}

const pendingBookmarks = new Set();

function bookmarkLabel(job) {
  return `${job.saved ? 'Unsave' : 'Save'} ${job.title} at ${job.company}`;
}

async function toggleBookmark(id) {
  if (pendingBookmarks.has(id)) return;
  const current = snapshot.roles.find(job => job.catalog && job.id === id);
  if (!current) return;
  pendingBookmarks.add(id);
  const note = $('#bookmark-note');
  note.className = 'visually-hidden';
  note.textContent = '';
  const buttons = () => [...document.querySelectorAll('[data-save]')].filter(item => item.dataset.save === id);
  for (const button of buttons()) button.setAttribute('aria-busy', 'true');
  try {
    const {job} = await getJSON(`/api/catalog/jobs/${encodeURIComponent(id)}/bookmark`, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({saved: !current.saved}),
    });
    for (const role of snapshot.roles) {
      if (role.catalog && role.id === id) role.saved = job.saved;
    }
    for (const button of buttons()) {
      button.setAttribute('aria-pressed', String(job.saved));
      button.setAttribute('aria-label', bookmarkLabel(job));
      button.title = bookmarkLabel(job);
    }
    note.textContent = job.saved ? 'Job saved.' : 'Job removed from Saved jobs.';
  } catch {
    note.className = 'message';
    note.textContent = 'Could not update your saved jobs. Refresh and try again.';
  } finally {
    pendingBookmarks.delete(id);
    for (const button of buttons()) button.removeAttribute('aria-busy');
  }
}

function roleRow(role) {
  const review = role.catalog ? `/jobs?job=${encodeURIComponent(role.id)}`
    : localLink(role.review_url, `/advisor?job_id=${encodeURIComponent(role.id)}`);
  const posting = publicLink(role.url);
  const source = publicLink(role.source_url);
  const sourceCredit = source && role.source_label
    ? `<a href="${safe(source)}" target="_blank" rel="noopener noreferrer">${safe(role.source_label)}</a>`
    : safe(role.source_label || 'Daily brief');
  const observed = displayDate(role.freshness?.last_observed || role.last_seen, {
    timeZone: snapshot.timezone, month: 'short', day: 'numeric',
  });
  const freshness = role.freshness?.first_observed_today ? 'First seen today' : observed ? `Seen ${observed}` : '';
  const mode = role.work_mode !== 'unknown' && role.work_mode_label;
  const skills = (role.skills || []).slice(0, 3).join(' · ');
  const status = role.recommendation === 'apply' ? 'Eligible'
    : role.recommendation === 'verify' ? 'Needs review'
      : role.status === 'imported' ? 'Imported' : role.status_label || 'Unassessed';
  const hint = role.status === 'imported' && status !== 'Imported' ? 'Imported' : '';
  const action = role.catalog
    ? `<button type="button" class="icon-link save-role" data-save="${safe(role.id)}"
      aria-label="${safe(bookmarkLabel(role))}" title="${safe(bookmarkLabel(role))}" aria-pressed="${Boolean(role.saved)}"
      aria-busy="${pendingBookmarks.has(role.id)}">${arrows('save')}</button>`
    : posting ? `<a href="${safe(posting)}" class="icon-link" target="_blank" rel="noopener noreferrer"
      aria-label="Open employer posting for ${safe(role.title)}">${arrows('external')}</a>` : '';
  return `<article class="role-row${role.catalog ? ' catalog-row' : ''}">
    <div class="role-meta identity">
      ${window.RoleTrail.employerMark(role.company)}
      <a class="role-title" href="${safe(review)}">${safe(role.title)}</a>
      <p>${safe(role.company)}${skills ? `<span class="skills"> · ${safe(skills)}</span>` : ''}</p>
    </div>
    <div class="role-location">${safe(role.location || 'Not listed')}${mode ? `<p>${safe(mode)}</p>` : ''}</div>
    <div class="role-source">
      <span class="role-status ${safe(role.recommendation)}">${safe(status)}</span>
      <p>${sourceCredit}${hint ? ` · ${hint}` : ''}${freshness ? ` · ${safe(freshness)}` : ''}</p>
    </div>
    <div class="role-end">${action}</div>
  </article>`;
}

function snapshotRow(opening) {
  const link = publicLink(opening.url);
  const title = safe(opening.title);
  const company = safe(opening.company);
  const location = safe(opening.location || 'Location not listed');
  const observed = displayDate(opening.freshness?.last_observed, {
    timeZone: snapshot.timezone, month: 'short', day: 'numeric', year: 'numeric',
  });
  return `<article class="role-row snapshot-row">
    <div class="role-meta">
      ${link ? `<a class="role-title" href="${safe(link)}" target="_blank" rel="noopener noreferrer">
        ${title}${arrows('external')}</a>` : `<strong class="role-title">${title}</strong>`}
      <p>${company} · ${location}</p>
      <p class="role-date">${observed ? `Snapshot checked ${safe(observed)}` : 'Snapshot check date unavailable'}</p>
      <p class="snapshot-requirements">${opening.requirements
        ? `<strong>Requirements</strong> ${safe(opening.requirements)}`
        : 'Requirements unavailable in snapshot.'}</p>
      ${opening.eligibility_review ? `<p><strong>Review note</strong> ${safe(opening.eligibility_review)}</p>` : ''}
      ${opening.advertised_compensation ? `<p><strong>Listed pay</strong> ${safe(opening.advertised_compensation)}</p>` : ''}
    </div>
  </article>`;
}

function paintRoles() {
  if (!snapshot) return;
  const options = snapshot.roles;
  const search = $('#role-search');
  if (!options.length) search.value = '';
  const query = search.value.trim().toLowerCase();
  const roles = options.filter(role =>
    (activeFilter === 'all' || role.recommendation === activeFilter)
      && (!query || [role.company, role.title, role.location].join(' ').toLowerCase().includes(query)));
  $('.role-controls').hidden = !options.length;
  const feedCount = snapshot.catalog?.total;
  const feedLoaded = snapshot.catalog?.jobs.length;
  $('#roles-caption').hidden = Boolean(snapshot.catalog && !(feedCount > feedLoaded));
  setText('#roles-caption', feedCount > feedLoaded
    ? `Includes the top ${number.format(feedLoaded)} of ${number.format(feedCount)} feed matches.`
    : 'Catalog unavailable. Showing the daily brief.');
  const list = $('#role-list');
  const setup = !options.length && !snapshot.scans.latest && snapshot.catalog;
  $('#roles-title').textContent = setup ? 'Add openings' : 'For you';
  $('.inbox-actions').hidden = Boolean(setup);
  if (setup) {
    const hasLeads = !snapshot.overview?.history_unavailable && snapshot.overview?.research?.pending;
    list.innerHTML = `<div class="setup">
      <p>Review each posting before adding it to your job list.</p>
      ${hasLeads ? `<a href="/leads#signals">${arrows('research')}<span><strong>Review leads</strong>
         Confirm the employer listing and role details</span>${arrows('arrow')}</a>` : ''}
      <a href="/connections#links">${arrows('plug')}<span><strong>Paste public links</strong>
        WhatsApp, LinkedIn, Telegram, Instagram or X</span>${arrows('arrow')}</a>
      <a href="/connections#eml">${arrows('outreach')}<span><strong>Import a job alert</strong>
        Open a saved email (.eml) on this device</span>${arrows('arrow')}</a>
      <a href="/jobs/import">${arrows('download')}<span><strong>Import a Jobs in BLR page</strong>
        Review the listings in a saved HTML file</span>${arrows('arrow')}</a>
    </div>`;
    return;
  }
  if (!roles.length) {
    const scanned = snapshot.scans.latest;
    const searchUrl = query ? `/jobs?view=all&q=${encodeURIComponent(query)}` : '/jobs?view=all';
    list.innerHTML = `<div class="empty-roles">
      <span class="metric-icon sage">${arrows('compass')}</span>
      <strong>${query ? 'No openings match this search' : !scanned && !options.length ? 'Your shortlist is empty' : activeFilter === 'apply'
        ? 'No eligible matches' : activeFilter === 'verify' ? 'No roles waiting for review' : 'No priority roles yet'}</strong>
      <p>${query ? 'Try a different company, title, or location.' : !scanned && !options.length
        ? 'Run a source scan to start finding postings.' : 'Check the full list of saved openings.'}</p>
      <a class="text-link" href="${safe(searchUrl)}">Browse jobs ${arrows('arrow')}</a>
    </div>`;
    return;
  }
  list.innerHTML = '<div class="columns" aria-hidden="true"><span>Role &amp; company</span><span>Location</span><span>Status &amp; source</span></div>' +
    roles.slice(0, roleLimit).map(roleRow).join('') +
    (roles.length > roleLimit
      ? '<button type="button" class="text-button role-more" id="show-more">Show more roles</button>' : '');
}

function paintImports() {
  const panel = $('#imported-openings');
  const openings = snapshot.private_pack.checked_openings;
  panel.hidden = !openings.length;
  if (!openings.length) return;
  const roles = $('#roles');
  if (snapshot.roles.length) roles.after(panel);
  else roles.before(panel);
  setText('#imports-caption', `${plural(snapshot.summary.checked_openings, 'snapshot')} from earlier checks. Confirm availability with the employer.`);
  $('#import-list').innerHTML = openings.slice(0, importLimit).map(snapshotRow).join('') +
    (openings.length > importLimit
      ? '<button type="button" class="text-button role-more" id="show-more-imports">Show more imported openings</button>' : '');
}

function paintPipeline(data) {
  const pipeline = data.pipeline;
  if (!pipeline.prepared && !pipeline.sent) {
    $('#pipeline-bars').innerHTML = `<p class="card-note">Your application history will appear here after you add a record.</p>
      <a class="text-link" href="/tracker">Open application tracker ${arrows('arrow')}</a>`;
    return;
  }
  const stages = [['Prepared', pipeline.prepared], ['Sent', pipeline.sent],
    ['First replies', pipeline.replies], ['Interview', pipeline.interview]];
  const max = Math.max(1, ...stages.map(([, count]) => count));
  $('#pipeline-bars').innerHTML = stages.map(([label, count]) =>
    `<div class="pipeline-item"><span>${label}</span>
      <span class="bar-track" aria-hidden="true"><span class="bar-fill" style="width:${100 * count / max}%"></span></span>
      <strong>${number.format(count)}</strong>
    </div>`).join('');
}

function paintInbox(overview) {
  const available = overview && !overview.history_unavailable;
  const pending = available ? overview.research?.pending : null;
  const platforms = [...new Set((overview?.research?.recent || []).map(link => link.platform).filter(Boolean))];
  $('#pending-metric').hidden = !pending;
  if (pending) setText('#metric-pending', number.format(pending));
  setText('#inbox-summary', !available ? 'Inbox counts unavailable. Open saved links.'
    : pending ? (platforms.length ? `Recent links · ${platforms.slice(0, 3).join(', ')}`
      : `${plural(pending, 'lead')} awaiting review`) : 'No links waiting for review');
  const channels = {gmail: 'Gmail', telegram: 'Telegram', instagram: 'Instagram', x: 'X'};
  const configured = Object.entries(channels)
    .filter(([key]) => overview?.intake?.[key]?.state === 'configured').map(([, label]) => label);
  if (overview) {
    setText('#source-settings', configured.length ? `Configured locally · ${configured.join(', ')}`
      : 'Add a public link from LinkedIn, WhatsApp, X, Telegram or Instagram.');
  }
  $('#source-settings').hidden = !overview;
}

function paintSources(data) {
  const scans = data.scans;
  const latest = scans.latest;
  const badge = $('#source-state');
  const badgeState = scans.interrupted ? 'interrupted' :
    scans.status === 'ok' && scans.stale ? 'stale' : scans.status;
  const labels = {ok: 'Checked today', stale: 'Scan due', partial: 'Partial coverage',
    failed: 'Failed', running: 'Scanning', not_run: 'No scans yet', interrupted: 'Interrupted'};
  badge.textContent = labels[badgeState] || 'Unavailable';
  badge.className = `source-state ${badgeState || ''}`;
  const boards = data.overview?.board_count;
  let details = boards ? `<p>${plural(boards, 'board endpoint')} configured.</p>`
    : '<p>Check employer boards and search feeds.</p>';
  if (latest) {
    const finished = displayDate(latest.finished || latest.started, {
      timeZone: data.timezone, month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
    });
    const successful = plural(latest.successful || 0, 'successful check');
    const failed = plural(latest.failures || 0, 'failed check');
    details = scans.interrupted ? '<p>The previous scan stopped. You can start another scan.</p>'
      : scans.status === 'running' ? '<p>A scan is running.</p>'
      : `<p>${safe(finished)} · <strong>${successful}</strong> · ${failed}</p>`;
    if (scans.status === 'partial') details += '<p>Openings from failed sources may be missing.</p>';
    if (scans.status === 'failed') details += '<p>Saved listings are still available.</p>';
    if (scans.status === 'ok' && scans.stale) details += '<p>Sources have not been checked today.</p>';
    const previous = scans.last_success;
    if (previous && previous.finished !== latest.finished) {
      const checked = displayDate(previous.finished, {
        timeZone: data.timezone, month: 'short', day: 'numeric', year: 'numeric',
        hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
      });
      if (checked) details += `<p>Last successful source checks: <time datetime="${safe(previous.finished)}">${safe(checked)}</time>${previous.scan_state === 'partial' ? ' · partial coverage' : ''}.</p>`;
    } else if (!previous && (scans.status === 'failed' || scans.interrupted)) {
      details += '<p>No successful source check recorded yet.</p>';
    }
  }
  $('#source-detail').innerHTML = details;
}

let healthTimer, healthVersion = 0;
async function loadBoardHealth() {
  const link = $('#site-nav [data-page="coverage"]');
  if (!link) return;
  clearTimeout(healthTimer);
  const version = ++healthVersion;
  const strip = $('#board-health');
  strip.href = link.href;
  strip.hidden = false;
  const stamp = $('#board-check');
  try {
    const {targets, finished_at, running, error, page_checks} = await getJSON('/api/coverage');
    if (version !== healthVersion) return;
    const counts = {};
    let found = 0, partial = 0;
    for (const row of targets) {
      if (row.jobs > 0 && ['jobs', 'partial'].includes(row.state)) {
        found++;
        if (row.state === 'partial') partial++;
      } else counts[row.state] = (counts[row.state] || 0) + 1;
    }
    const parts = [`${number.format(found)} of ${plural(targets.length, 'board')} returned jobs`];
    if (partial) parts[0] += ` (${number.format(partial)} partial)`;
    if (page_checks?.pages) parts.push(number.format(page_checks.pages) + ' searchable web pages');
    for (const state of ['empty', 'partial', 'failed', 'unsupported', 'unchecked']) {
      if (counts[state]) parts.push(`${number.format(counts[state])} ${state}`);
    }
    setText('#board-summary', !targets.length ? 'No employer boards configured'
      : counts.unchecked === targets.length ? `${plural(targets.length, 'board')} awaiting a first check`
      : parts.join(' · '));
    const date = displayDate(finished_at, {month:'short', day:'numeric', hour:'numeric', minute:'2-digit'});
    const age = Date.now() - Date.parse(finished_at);
    const old = age >= 86400000;
    stamp.textContent = running ? 'Checking sources…' : error ? 'Check interrupted'
      : !date ? 'View details' : age < -300000 ? 'Check system clock'
      : `${old ? 'Last checked' : 'Checked'} ${date}`;
    stamp.classList.toggle('attention', Boolean(error || old || age < -300000));
    if (running) healthTimer = setTimeout(() => {
      if (!document.hidden) loadBoardHealth();
    }, 5000);
  } catch {
    if (version !== healthVersion) return;
    setText('#board-summary', 'Checks unavailable. Open source health to retry.');
    stamp.textContent = '';
  }
}

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) loadBoardHealth();
});

async function loadDashboard() {
  $('#dashboard-error').hidden = true;
  try {
    const [data, preferences, catalog, overview] = await Promise.all([
      getJSON('/api/brief'),
      getJSON('/api/profile').catch(() => null),
      getJSON(catalogUrl).catch(() => null),
      getJSON('/api/sources/overview').catch(() => null),
    ]);
    data.profileConfigured = preferences?.configured;
    data.catalog = catalog;
    data.overview = overview;
    data.roles = roleOptions(data);
    snapshot = data;
    const today = $('#today');
    today.replaceChildren();
    today.insertAdjacentHTML('afterbegin', arrows('calendar'));
    today.append(displayDate(data.date, {timeZone: 'UTC', weekday: 'long', month: 'long', day: 'numeric'}));
    today.hidden = false;
    setText('#dashboard-summary', firstVisit(data) ? 'Start with a job alert, a public link or an employer scan.'
      : 'Check imported links and follow up on applications.');
    paintInbox(overview);
    paintBrief(data);
    paintNext(data);
    paintScanButton();
    paintMetrics(data);
    if (!data.roles.length && activeFilter !== 'all') selectFilter('all');
    else paintRoles();
    paintImports();
    paintPipeline(data);
    paintSources(data);
    return data;
  } catch {
    $('#dashboard-error').hidden = false;
    if (!snapshot) {
      setText('#brief-title', 'Brief unavailable');
      setText('#next-list', 'Your action plan is unavailable.');
      setText('#role-list', 'Priority roles are unavailable.');
      setText('#pipeline-bars', 'The application pipeline is unavailable.');
      setText('#source-state', 'Unavailable');
    }
    return null;
  } finally {
    for (const id of ['#next-list', '#role-list', '#pipeline-bars', '#source-detail']) {
      $(id).setAttribute('aria-busy', 'false');
    }
  }
}

function paintScanButton() {
  const disabled = !scanReady || scanRunning;
  $('#scan-button').disabled = disabled;
  setText('#scan-button span', scanRunning ? 'Scanning sources…' : 'Scan sources');
  $('#brief-action').disabled = disabled;
  document.querySelectorAll('[data-start-scan]').forEach(button => { button.disabled = disabled; });
}

async function monitorScan(current) {
  try {
    let task = current || await getJSON('/api/task/find');
    while (task.state === 'running') {
      await new Promise(resolve => setTimeout(resolve, 1000));
      task = await getJSON('/api/task/find');
    }
    loadBoardHealth();
    const data = await loadDashboard();
    const scan = data?.scans?.latest;
    let message;
    if (task.state === 'error' || scan?.scan_state === 'failed') {
      message = 'The scan did not complete successfully. Check your connections and try again.';
    } else if (task.state === 'done') {
      const completion = scan?.scan_state === 'partial' ? 'Scan finished with partial coverage.' : 'Scan finished.';
      message = `${completion} ${plural(task.new || 0, 'new posting')} saved.`;
    } else {
      message = 'There is no active scan.';
    }
    setText('#scan-live', message);
  } catch {
    setText('#scan-live', 'Could not check the scan. Refresh the dashboard and try again.');
  } finally {
    scanRunning = false;
    paintScanButton();
  }
}

async function beginScan() {
  if (!scanReady || scanRunning) return;
  scanRunning = true;
  paintScanButton();
  setText('#scan-live', 'Checking configured sources…');
  try {
    await getJSON('/api/find', {method: 'POST'});
  } catch (error) {
    if (error.status === 409) {
      const task = await getJSON('/api/task/find').catch(() => null);
      if (task?.state === 'running') {
        await monitorScan(task);
        return;
      }
      await loadDashboard();
      setText('#scan-live', 'Another scan is already running. Reload to check progress.');
    } else {
      setText('#scan-live', 'Unable to start a scan. Try again.');
    }
    scanRunning = false;
    paintScanButton();
    return;
  }
  await monitorScan();
}

$('#brief-action').addEventListener('click', beginScan);
$('#scan-button').addEventListener('click', beginScan);
$('#retry').addEventListener('click', loadDashboard);
$('#eligible-metric').addEventListener('click', event => {
  event.preventDefault();
  activateRoles('apply');
});
document.addEventListener('click', event => {
  if (event.target.closest('[data-start-scan]')) beginScan();
  const roleLink = event.target.closest('[data-role-filter]');
  if (roleLink?.dataset.roleFilter) {
    event.preventDefault();
    activateRoles(roleLink.dataset.roleFilter);
  }
});
document.querySelectorAll('[data-filter]').forEach(button => {
  button.addEventListener('click', () => selectFilter(button.dataset.filter));
});
$('#role-search').addEventListener('input', () => {
  roleLimit = 6;
  paintRoles();
});
$('#role-list').addEventListener('click', event => {
  const bookmark = event.target.closest('[data-save]');
  if (bookmark) return toggleBookmark(bookmark.dataset.save);
  if (event.target.id !== 'show-more') return;
  const previousLimit = roleLimit;
  roleLimit += 6;
  paintRoles();
  $('#role-list').querySelectorAll('.role-title')[previousLimit]?.focus({preventScroll: true});
});
$('#import-list').addEventListener('click', event => {
  if (event.target.id !== 'show-more-imports') return;
  const previousLimit = importLimit;
  importLimit += 3;
  paintImports();
  const nextOpening = $('#import-list').querySelectorAll('.snapshot-row')[previousLimit];
  const focusTarget = nextOpening?.querySelector('a') || $('#imported-openings');
  focusTarget.focus({preventScroll: true});
});

async function initialize() {
  loadBoardHealth();
  const [data, task] = await Promise.all([
    loadDashboard(),
    getJSON('/api/task/find').catch(() => null),
  ]);
  scanReady = true;
  scanRunning = task?.state === 'running';
  paintScanButton();
  if (scanRunning) {
    setText('#scan-live', 'Checking configured sources…');
    await monitorScan(task);
  } else if (data?.scans?.status === 'running' && !data.scans.interrupted) {
    setText('#scan-live', 'A scheduled scan may be running. Reload to check progress.');
  }
}
initialize();
