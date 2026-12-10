'use strict';

try {
  if (localStorage.getItem('roletrail-theme') === 'dark') document.documentElement.dataset.theme = 'dark';
} catch { /* The page works without local storage. */ }

const $ = selector => document.querySelector(selector);
let selectedJob = new URLSearchParams(location.search).get('job') || '';
const inactive = new Set(['closed', 'expired', 'archived', 'withdrawn']);
const nextCommands = new Set(['start', 'draft_resume']);
const commandText = $('#command-text');
const commandForm = $('#command-form');
const confirmButton = $('#confirm-command');
const cancelButton = $('#cancel-command');
const confirmations = {
  start: 'Confirm and start', save: 'Confirm and save',
  resume: 'Confirm and resume', draft_resume: 'Confirm and create draft',
};
let state;
let busy = false;
let searchRequest;

function jobURL(path, id, extras = {}) {
  return path + '?' + new URLSearchParams({...extras, job: id});
}

function localURL(value) {
  if (typeof value !== 'string' || !value.startsWith('/')) return null;
  try {
    const url = new URL(value, location.origin);
    return url.origin === location.origin ? url.pathname + url.search + url.hash : null;
  } catch {
    return null;
  }
}

function setLink(link, value) {
  const href = localURL(value);
  link.hidden = !href;
  if (href) link.href = href;
  else link.removeAttribute('href');
}

function textNode(tag, text, className = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function getJSON(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    throw new Error(typeof data?.detail === 'string' ? data.detail : 'The workspace could not complete this request. Try again.');
  }
  return data;
}

function jobList(list, jobs, current) {
  list.replaceChildren(...jobs.map(job => {
    const item = document.createElement('li');
    const link = document.createElement('a');
    const id = job.job_id || job.id;
    link.href = jobURL('/agent', id);
    if (id === current) link.setAttribute('aria-current', 'page');
    link.append(textNode('strong', job.title), textNode('small', [job.company, job.location].filter(Boolean).join(' · ')));
    item.append(link);
    return item;
  }));
  list.hidden = !jobs.length;
}

function renderVacancy(vacancy, next) {
  $('#current-job').hidden = !vacancy;
  $('#current-empty').hidden = Boolean(vacancy);
  if (!vacancy) return;
  $('#job-title').textContent = vacancy.title;
  $('#job-company').textContent = vacancy.company;
  setLink($('#job-detail'), jobURL('/jobs', vacancy.job_id, {view: 'all'}));
  const actionable = !vacancy.applied && !inactive.has(vacancy.status);
  setLink($('#job-autofill'), actionable ? jobURL('/autofill', vacancy.job_id) : null);
  $('#start-job').hidden = !actionable || Boolean(vacancy.run) || next?.id === 'start';
  const facts = [
    ['Shortlist', vacancy.saved ? 'Saved' : 'Unsaved'],
    ['Résumé', vacancy.approved_resume_version && vacancy.approved_resume_version === vacancy.latest_resume_version ? 'Approved' :
      vacancy.resume_versions ? 'Draft available' : 'Awaiting draft'],
    ['Application', vacancy.tracker_stage ? vacancy.tracker_stage.replaceAll('_', ' ') :
      vacancy.applied ? 'Recorded' : 'Awaiting record'],
    ['Workflow', vacancy.run ? 'In progress' : 'Not started'],
  ];
  $('#job-facts').replaceChildren(...facts.map(([label, value]) => {
    const row = document.createElement('div');
    row.append(textNode('dt', label), textNode('dd', value));
    return row;
  }));
}

function renderNext(next) {
  $('#next-panel').hidden = !next;
  if (!next) return;
  $('#next-title').textContent = next.label;
  $('#next-detail').textContent = next.detail;
  const action = $('#next-command');
  action.hidden = !nextCommands.has(next.id);
  action.dataset.command = action.hidden ? '' : next.id;
  action.textContent = next.label;
  setLink($('#next-link'), action.hidden ? next.href : null);
  $('#next-link-label').textContent = next.label;
}

function renderQueues(queues) {
  $('#queues-panel').hidden = !queues.length;
  $('#queues').replaceChildren(...queues.map(queue => {
    const item = document.createElement('li');
    const href = localURL(queue.href);
    const content = document.createElement(href ? 'a' : 'article');
    if (href) content.href = href;
    if (Number.isInteger(queue.count)) content.append(textNode('div', queue.count.toLocaleString(), 'queue-count'));
    content.append(textNode('strong', queue.label), textNode('p', queue.detail));
    item.append(content);
    return item;
  }));
}

function render(data) {
  state = data;
  renderVacancy(data.vacancy, data.next);
  renderNext(data.next);
  jobList($('#recent-jobs'), data.recent, data.vacancy?.job_id);
  $('#recent-panel').hidden = !data.recent.length;
  renderQueues(data.queues);
  updateControls();
}

function updateControls() {
  for (const control of document.querySelectorAll('#command-form input, #command-form button, .example, #next-command, #start-job, #confirm-command')) {
    control.disabled = busy || !state;
  }
}

function feedback(message, {error = false, href = null, confirm = null} = {}) {
  const panel = $('#command-feedback');
  panel.hidden = false;
  panel.classList.toggle('error', error);
  const status = $('#command-result');
  const alert = $('#command-error');
  status.hidden = error;
  status.textContent = error ? '' : message;
  alert.hidden = !error;
  alert.textContent = error ? message : '';
  setLink($('#command-link'), href);
  confirmButton.hidden = !Object.hasOwn(confirmations, confirm);
  cancelButton.hidden = confirmButton.hidden;
  confirmButton.dataset.command = confirmButton.hidden ? '' : confirm;
  confirmButton.textContent = confirmButton.hidden ? '' : confirmations[confirm];
}

async function runCommand(command, {reveal = false} = {}) {
  if (!state || busy) return;
  busy = true;
  updateControls();
  feedback('Working…');
  if (reveal) $('#command-feedback').scrollIntoView({block: 'nearest'});
  try {
    const job = state.vacancy?.job_id || selectedJob;
    const data = await getJSON('/api/agent/command', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...command, ...(job ? {job} : {})}),
    });
    const changedJob = data.vacancy && data.vacancy.job_id !== selectedJob;
    if (changedJob) {
      selectedJob = data.vacancy.job_id;
      history.replaceState(null, '', jobURL('/agent', selectedJob));
    }
    render(data);
    if (command.confirmed || changedJob) window.dispatchEvent(new Event('workflow-updated'));
    feedback(data.result?.message || 'Workspace updated.', {
      href: data.result?.href, confirm: data.result?.confirm_command,
    });
  } catch (error) {
    feedback(error.message, {error: true});
  } finally {
    busy = false;
    updateControls();
    if (!confirmButton.hidden) confirmButton.focus();
  }
}

async function loadState() {
  $('#state-status').hidden = false;
  $('#state-error').hidden = true;
  $('#command-feedback').hidden = true;
  state = null;
  updateControls();
  const url = selectedJob ? jobURL('/api/agent/state', selectedJob) : '/api/agent/state';
  try {
    render(await getJSON(url));
  } catch (error) {
    $('#state-error-message').textContent = error.message;
    $('#state-error').hidden = false;
    $('#clear-invalid-job').hidden = !selectedJob;
    $('#current-empty').hidden = false;
  } finally {
    $('#state-status').hidden = true;
  }
}

const searchForm = $('#job-search');
searchForm.addEventListener('submit', async event => {
  event.preventDefault();
  const query = $('#job-query').value.trim();
  if (!query) return;
  searchRequest?.abort();
  const controller = new AbortController();
  searchRequest = controller;
  const status = $('#search-status');
  const results = $('#search-results');
  const params = new URLSearchParams({view: 'all', sort: 'relevance', q: query, limit: 8});
  status.textContent = 'Searching the catalog…';
  status.hidden = false;
  results.hidden = true;
  try {
    const {jobs, total} = await getJSON('/api/catalog/jobs?' + params, {signal: controller.signal});
    if (controller.signal.aborted) return;
    jobList(results, jobs, state?.vacancy?.job_id);
    status.textContent = !total ? 'No matching jobs.' : total > jobs.length ?
      'Showing ' + jobs.length + ' of ' + total.toLocaleString() + ' matches. Narrow your search to see fewer results.' :
      total === 1 ? '1 matching job.' : total.toLocaleString() + ' matching jobs.';
  } catch (error) {
    if (!controller.signal.aborted) status.textContent = error.message;
  }
});

for (const example of document.querySelectorAll('.example')) {
  example.addEventListener('click', () => {
    commandText.value = example.textContent;
    commandText.focus();
  });
}
commandForm.addEventListener('submit', event => {
  event.preventDefault();
  const text = commandText.value.trim();
  if (text) runCommand({text});
});
$('#start-job').addEventListener('click', () => runCommand({command: 'start'}, {reveal: true}));
$('#next-command').addEventListener('click', event => runCommand({command: event.currentTarget.dataset.command}, {reveal: true}));
confirmButton.addEventListener('click', () => runCommand({command: confirmButton.dataset.command, confirmed: true}));
cancelButton.addEventListener('click', () => {
  feedback('Command canceled.');
  commandText.focus();
});
$('#retry-state').addEventListener('click', loadState);
window.addEventListener('pageshow', event => {
  if (event.persisted && !busy) loadState();
});
loadState();
