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
let scanRunning = false;
let briefAction;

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
    url: outreach ? application ? '#next-title' : '/outreach' : '/tracker?view=due',
  };
}

function paintBrief(data) {
  const counts = data.summary;
  let title, description, label;
  if (counts.apply) {
    title = counts.apply === 1 ? 'One role ready to review'
      : `${number.format(counts.apply)} roles ready to review`;
    description = 'Check the employer’s posting and see how each role matches your experience.';
    label = 'Review eligible roles';
    briefAction = () => activateRoles('apply');
  } else if (counts.verify) {
    title = counts.verify === 1 ? 'One role needs a closer look'
      : `${number.format(counts.verify)} roles need a closer look`;
    description = 'Confirm the missing experience or location details on the employer’s posting.';
    label = 'Review openings';
    briefAction = () => activateRoles('verify');
  } else if (counts.checked_openings) {
    title = counts.checked_openings === 1 ? 'One checked opening to revisit'
      : `${number.format(counts.checked_openings)} checked openings to revisit`;
    description = 'Review the imported snapshots and confirm each role on the employer’s site.';
    label = 'Review checked openings';
    briefAction = () => activateRoles('checked');
  } else if (counts.followups) {
    title = 'Follow-ups are due';
    description = `Check the next step for ${plural(counts.followups, 'record')}.`;
    label = 'Open follow-ups';
    briefAction = () => { location.href = dueQueues(data).url; };
  } else if (!data.scans?.last_success && !data.scans?.latest?.successful) {
    title = 'Start with a source scan';
    description = 'Check employer boards and other configured sources for software and AI openings.';
    label = 'Run a scan';
    briefAction = beginScan;
  } else if (data.scans.stale) {
    title = 'Check for fresh openings';
    description = 'Run a scan to update your saved openings and today’s recommendations.';
    label = 'Run a scan';
    briefAction = beginScan;
  } else {
    title = 'No priority roles today';
    description = 'Browse saved jobs or bring a lead into your research inbox.';
    label = 'Browse saved jobs';
    briefAction = () => { location.href = '/workbench#jobs'; };
  }
  setText('#brief-title', title);
  setText('#brief-description', description);
  const action = $('#brief-action');
  action.innerHTML = `${label} ${arrows('arrow')}`;
  action.disabled = scanRunning && briefAction === beginScan;
  action.hidden = false;
}

function nextItem(title, caption, url, icon, tint) {
  return `<a class="next-item" href="${safe(url)}">
    <span class="metric-icon ${tint}">${arrows(icon)}</span>
    <span class="next-copy"><strong>${safe(title)}</strong><small>${safe(caption)}</small></span>
    ${arrows('arrow')}
  </a>`;
}

function followupLink(url) {
  const link = localLink(url, '/tracker?view=due');
  return link.startsWith('/tracker?id=') && !link.includes('#') ? link + '#record' : link;
}

function paintNext(data) {
  const counts = data.summary;
  const queues = dueQueues(data);
  const actions = queues.application && queues.outreach ? [
    nextItem('Application follow-ups', plural(queues.application, 'record') + ' due',
      '/tracker?view=due', 'clock', 'sand'),
    nextItem('Outreach follow-ups', plural(queues.outreach, 'record') + ' due',
      '/outreach', 'outreach', 'blue'),
  ] : (data.followups || []).slice(0, 2).map(followup =>
    nextItem(`Follow up with ${followup.company}`, followup.role, followupLink(followup.url), 'clock', 'sand'));
  if (counts.apply) {
    actions.push(nextItem('Review eligible roles', plural(counts.apply, 'match'), '#roles', 'match', 'lime'));
  } else if (counts.verify) {
    actions.push(nextItem('Verify role requirements', plural(counts.verify, 'opening'), '#roles', 'search', 'sand'));
  }
  if (counts.checked_openings) {
    actions.push(nextItem('Recheck imported openings', plural(counts.checked_openings, 'snapshot'),
      '#checked-openings', 'briefcase', 'lime'));
  }
  if (!actions.length) {
    actions.push(nextItem('Check source coverage', 'See the latest discovery run', '#sources-title', 'source', 'sage'));
  }
  actions.push(nextItem('Review research leads', counts.research_leads
    ? plural(counts.research_leads, 'saved lead') : 'Open the research inbox', '/leads', 'research', 'sage'));
  actions.push(counts.research_leads
    ? nextItem('Prepare a résumé', 'Start from a job description', '/workbench#tailor', 'file', 'blue')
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
  for (const [name, count] of [['all', counts.priorities], ['apply', counts.apply],
    ['verify', counts.verify], ['checked', counts.checked_openings]]) {
    setText(`#count-${name}`, number.format(count));
  }
  $('[data-filter="checked"]').hidden = !counts.checked_openings;
}

function roleRow(role) {
  const review = localLink(role.review_url, `/advisor?job_id=${encodeURIComponent(role.id)}`);
  const posting = publicLink(role.url);
  const eligible = role.recommendation === 'apply';
  const initial = Array.from((role.company || '?').trim())[0] || '?';
  const location = role.location || 'Location not listed';
  const source = publicLink(role.source_url);
  const sourceCredit = source && role.source_label
    ? ` · <a href="${safe(source)}" target="_blank" rel="noopener noreferrer">${safe(role.source_label)}</a>`
    : '';
  return `<article class="role-row">
    <span class="role-logo" aria-hidden="true">${safe(initial.toUpperCase())}</span>
    <div class="role-meta">
      <a class="role-title" href="${safe(review)}">${safe(role.title)}</a>
      <p>${safe(role.company)} · ${safe(location)}${sourceCredit}</p>
    </div>
    <div class="role-end">
      <span class="role-status ${eligible ? 'apply' : 'verify'}">${eligible ? 'Eligible' : 'Needs review'}</span>
      ${posting ? `<a href="${safe(posting)}" class="icon-link" target="_blank" rel="noopener noreferrer"
        aria-label="Open employer posting for ${safe(role.title)}">${arrows('external')}</a>` : ''}
    </div>
  </article>`;
}

function snapshotRow(opening) {
  const link = publicLink(opening.url);
  const title = safe(opening.title);
  const company = safe(opening.company);
  const location = safe(opening.location || 'Location not listed');
  const initial = Array.from((opening.company || '?').trim())[0] || '?';
  const observed = displayDate(opening.freshness?.last_observed, {
    timeZone: snapshot.timezone, month: 'short', day: 'numeric', year: 'numeric',
  });
  return `<article class="role-row snapshot-row">
    <span class="role-logo" aria-hidden="true">${safe(initial.toUpperCase())}</span>
    <div class="role-meta">
      ${link ? `<a class="role-title" href="${safe(link)}" target="_blank" rel="noopener noreferrer">
        ${title}${arrows('external')}</a>` : `<strong class="role-title">${title}</strong>`}
      <p>${company} · ${location}${observed ? ` · Checked ${safe(observed)}` : ''}</p>
      <p class="snapshot-requirements">${opening.requirements
        ? `<strong>Requirements</strong> ${safe(opening.requirements)}`
        : 'Requirements unavailable in snapshot.'}</p>
      ${opening.eligibility_review ? `<p><strong>Review note</strong> ${safe(opening.eligibility_review)}</p>` : ''}
      ${opening.advertised_compensation ? `<p><strong>Listed pay</strong> ${safe(opening.advertised_compensation)}</p>` : ''}
    </div>
    <span class="role-status">Snapshot</span>
  </article>`;
}

function paintRoles() {
  if (!snapshot) return;
  const query = $('#role-search').value.trim().toLowerCase();
  const checked = activeFilter === 'checked';
  const options = checked ? snapshot.private_pack.checked_openings : snapshot.priorities;
  const roles = options.filter(role =>
    (checked || activeFilter === 'all' || role.recommendation === activeFilter)
      && (!query || [role.company, role.title, role.location].join(' ').toLowerCase().includes(query)));
  setText('#roles-title', checked ? 'Checked openings' : 'Priority roles');
  setText('#roles-caption', checked ? 'Imported snapshots. Confirm availability and requirements with the employer.'
    : 'Openings ranked for your search.');
  setText('#roles-browse span', checked ? 'Research inbox' : 'Browse all jobs');
  $('#roles-browse').href = checked ? '/leads' : '/workbench#jobs';
  const list = $('#role-list');
  if (!roles.length) {
    const searchUrl = checked ? '/leads'
      : query ? `/workbench?q=${encodeURIComponent(query)}#jobs` : '/workbench#jobs';
    list.innerHTML = `<div class="empty-roles">
      <span class="metric-icon sage">${arrows('compass')}</span>
      <strong>${query ? 'No openings match this search' : activeFilter === 'apply'
        ? 'No eligible matches' : activeFilter === 'verify' ? 'No roles waiting for review' : 'No priority roles yet'}</strong>
      <p>${query ? 'Try a different company, title, or location.' : 'Check the full list of saved openings.'}</p>
      <a class="text-link" href="${safe(searchUrl)}">${checked ? 'Research inbox' : 'Browse jobs'} ${arrows('arrow')}</a>
    </div>`;
    return;
  }
  list.innerHTML = roles.slice(0, roleLimit).map(checked ? snapshotRow : roleRow).join('') +
    (roles.length > roleLimit
      ? '<button type="button" class="text-button role-more" id="show-more">Show more roles</button>' : '');
}

function paintPipeline(data) {
  const pipeline = data.pipeline;
  const stages = [['Prepared', pipeline.prepared], ['Sent', pipeline.sent],
    ['First replies', pipeline.replies], ['Interview', pipeline.interview]];
  const max = Math.max(1, ...stages.map(([, count]) => count));
  $('#pipeline-bars').innerHTML = stages.map(([label, count]) =>
    `<div class="pipeline-item"><span>${label}</span>
      <span class="bar-track" aria-hidden="true"><span class="bar-fill" style="width:${100 * count / max}%"></span></span>
      <strong>${number.format(count)}</strong>
    </div>`).join('');
}

function paintSources(data) {
  const scans = data.scans;
  const latest = scans.latest;
  const badge = $('#source-state');
  const badgeState = scans.interrupted ? 'interrupted' :
    scans.status === 'ok' && scans.stale ? 'stale' : scans.status;
  const labels = {ok: 'Checked today', stale: 'Scan due', partial: 'Partial',
    failed: 'Failed', running: 'Scanning', not_run: 'Awaiting scan', interrupted: 'Interrupted'};
  badge.textContent = labels[badgeState] || 'Unavailable';
  badge.className = `source-state ${badgeState || ''}`;
  let details = '<p>Run a scan to check your sources.</p>';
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
  }
  $('#source-detail').innerHTML = details;
}

async function loadDashboard() {
  $('#dashboard-error').hidden = true;
  try {
    const data = await getJSON('/api/brief');
    const firstLoad = !snapshot;
    snapshot = data;
    const today = $('#today');
    today.replaceChildren();
    today.insertAdjacentHTML('afterbegin', arrows('calendar'));
    today.append(displayDate(data.date, {timeZone: 'UTC', weekday: 'long', month: 'long', day: 'numeric'}));
    today.hidden = false;
    paintBrief(data);
    paintNext(data);
    paintMetrics(data);
    if (firstLoad && data.summary.checked_openings && !data.summary.priorities) selectFilter('checked');
    else paintRoles();
    paintPipeline(data);
    paintSources(data);
    return data;
  } catch {
    $('#dashboard-error').hidden = false;
    if (!snapshot) {
      setText('#brief-title', 'Brief unavailable');
      setText('#next-list', 'Next steps are unavailable.');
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
  $('#scan-button').disabled = scanRunning;
  setText('#scan-button span', scanRunning ? 'Scanning sources…' : 'Scan sources');
  if (briefAction === beginScan) $('#brief-action').disabled = scanRunning;
}

async function monitorScan(current) {
  try {
    let task = current || await getJSON('/api/task/find');
    while (task.state === 'running') {
      await new Promise(resolve => setTimeout(resolve, 1000));
      task = await getJSON('/api/task/find');
    }
    const data = await loadDashboard();
    const scan = data?.scans?.latest;
    let message;
    if (task.state === 'error' || scan?.scan_state === 'failed') {
      message = 'The scan did not complete successfully. Check your connections and try again.';
    } else if (task.state === 'done') {
      message = `${plural(task.new || 0, 'new posting')} saved.`;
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
  if (scanRunning) return;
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

$('#menu-toggle').addEventListener('click', function () {
  const open = this.getAttribute('aria-expanded') === 'true';
  this.setAttribute('aria-expanded', String(!open));
  this.setAttribute('aria-label', open ? 'Show navigation' : 'Hide navigation');
});
$('#brief-action').addEventListener('click', () => briefAction?.());
$('#scan-button').addEventListener('click', beginScan);
$('#retry').addEventListener('click', loadDashboard);
$('#eligible-metric').addEventListener('click', event => {
  event.preventDefault();
  activateRoles('apply');
});
$('#next-list').addEventListener('click', event => {
  const roleLink = event.target.closest('a[href="#roles"], a[href="#checked-openings"]');
  if (!roleLink) return;
  event.preventDefault();
  activateRoles(roleLink.hash === '#checked-openings' ? 'checked' : snapshot.summary.apply ? 'apply' : 'verify');
});
document.querySelectorAll('[data-filter]').forEach(button => {
  button.addEventListener('click', () => selectFilter(button.dataset.filter));
});
$('#role-search').addEventListener('input', () => {
  roleLimit = 6;
  paintRoles();
});
$('#role-list').addEventListener('click', event => {
  if (event.target.id !== 'show-more') return;
  const previousLimit = roleLimit;
  roleLimit += 6;
  paintRoles();
  $('#role-list').querySelectorAll('.role-title')[previousLimit]?.focus({preventScroll: true});
});

async function initialize() {
  const [data, task] = await Promise.all([
    loadDashboard(),
    getJSON('/api/task/find').catch(() => null),
  ]);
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
