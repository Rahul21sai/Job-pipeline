// Composed into the catalog closure. Keep all personal content in the open dialog.
function reviewTabs() {
  return `<div class="review-tabs" role="tablist" aria-label="Job review">
    <button type="button" role="tab" id="tab-overview" aria-controls="panel-overview" aria-selected="true">Overview</button>
    <button type="button" role="tab" id="tab-evidence" aria-controls="panel-evidence" aria-selected="false" tabindex="-1">Résumé evidence</button>
    <button type="button" role="tab" id="tab-referral" aria-controls="panel-referral" aria-selected="false" tabindex="-1">Referral draft</button>
  </div>`;
}

function selectReviewTab(tab) {
  const tabs = [...tab.parentElement.querySelectorAll('[role=tab]')];
  const current = tabs.findIndex(item => item.getAttribute('aria-selected') === 'true');
  const target = tabs.indexOf(tab);
  if (current === target) return;
  const detail = $('#detail');
  detail.style.setProperty('--tab-index', target);
  detail.style.setProperty('--tab-offset', target > current ? '10px' : '-10px');
  for (const item of tabs) {
    item.tabIndex = item === tab ? 0 : -1;
    item.setAttribute('aria-selected', item === tab);
    document.getElementById(item.getAttribute('aria-controls')).hidden = item !== tab;
  }
  detail.scrollTop = 0;
  tab.focus({preventScroll: true});
}

$('#detail').addEventListener('keydown', event => {
  if (!event.target.matches('[role=tab]')) return;
  const tabs = [...event.target.parentElement.querySelectorAll('[role=tab]')];
  const index = tabs.indexOf(event.target);
  const target = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: tabs.length - 1}[event.key];
  if (typeof target !== 'number') return;
  event.preventDefault();
  selectReviewTab(tabs[(target + tabs.length) % tabs.length]);
});

$('#detail').addEventListener('click', async event => {
  const control = event.target.closest('button');
  if (!control) return;
  if (control.matches('[role=tab]')) selectReviewTab(control);
  if (control.matches('[data-evidence]')) selectReviewTab($('#tab-evidence'));
  if (control.matches('[data-review-retry]')) loadReview(detailJob, detailRequest.signal);
  if (!control.matches('[data-copy-referral]')) return;
  const field = $('#referral-text');
  const status = $('#copy-status');
  const text = field.value.trim();
  if (!text) {
    field.focus();
    status.textContent = 'Add a message before copying.';
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
    status.textContent = 'Copied to clipboard.';
  } catch {
    field.select();
    status.textContent = 'Text selected. Use Copy on your device.';
  }
});

function availabilityHTML(check) {
  const checked = observationLabel(check.checked_at);
  return `<details data-check="${safe(check.state)}">
    <summary><span></span><strong>${safe(check.label)}</strong>
      ${checked ? `<time>Last checked ${safe(checked)}</time>` : '<time>No verified check</time>'}
      ${icon('chev')}</summary>
    <p>${safe(check.note)} ${check.source ? `<code>${safe(check.source)}</code>` : ''}</p>
  </details>`;
}

function reviewSummary(review) {
  const required = review.requirements.filter(item => item.kind === 'required');
  const count = required.filter(item => item.status === 'supported').length;
  const ready = review.state === 'ready' && required.length;
  const headline = ready ? `${count} of ${required.length} required items supported` : 'Résumé evidence';
  const sub = ready ? `Approved version #${review.version} · Review each match in context.` : review.note;
  const meter = ready ? `<span class="review-meter" aria-hidden="true">${required.map(item =>
    `<i class="${safe(item.status)}"></i>`).join('')}</span>` : '';
  return `<button type="button" data-evidence><span class="summary-glyph">${icon('file')}</span>
    <span><strong>${safe(headline)}</strong><small>${safe(sub)}</small></span>
    ${meter}${icon('arrow')}</button>`;
}

function requirementHTML(item) {
  const states = {supported:'Supported', partial:'Partial', missing:'No evidence', unverified:'Review'};
  return `<li class="claim ${safe(item.status)}">
    <div><h3>${safe(item.text)}</h3><span class="claim-status">${safe(states[item.status])}</span></div>
    ${item.evidence ? `<blockquote><span>Line ${safe(item.line)}</span> ${safe(item.evidence)}</blockquote>` : ''}
    <p>${safe(item.reason)}</p>
  </li>`;
}

function evidenceHTML(job, review) {
  const groups = ['required', 'preferred'].map(kind => {
    const rows = review.requirements.filter(row => row.kind === kind);
    if (!rows.length) return '';
    return `<section><h2>${kind === 'required' ? 'Required' : 'Preferred'} <span>${rows.length}</span></h2>
      <ul>${rows.map(requirementHTML).join('')}</ul></section>`;
  }).join('');
  return `<div class="review-intro">
    <div><h2>${review.state === 'ready' ? 'Approved résumé #' + safe(review.version) : 'Requirement review'}</h2>
      <p>${safe(review.note)}</p></div>
    <a href="/resume?job=${encodeURIComponent(job.id)}">Open studio ${icon('arrow')}</a>
  </div>${groups}`;
}

function referralHTML(job, referral) {
  const warning = referral.prior ? `<p class="prior-request">Previous activity · ${safe(referral.prior)}. Check for an earlier request before sharing.</p>` : '';
  const url = externalURL(referral.url);
  if (!url) return `<div class="draft"><h2>Referral unavailable</h2><p>${safe(referral.note)}</p>${warning}</div>`;
  const ref = referral.requisition ? 'Requisition ' + referral.requisition : 'Job ID ' + referral.posting_id;
  const message = [
    referral.contact ? 'Hi ' + referral.contact + ',' : 'Hi,',
    `I’m interested in the ${job.title} role at ${job.company} (${ref}). Would you be comfortable referring me?`,
    referral.achievement ? 'One relevant example from my résumé\n“' + referral.achievement + '”' : '',
    url,
    'Thanks for considering it!'
  ].filter(Boolean).join('\n\n');
  return `<div class="draft">
    <div><h2>${referral.contact ? safe(referral.contact) : 'Referral request'}</h2><code>${safe(ref)}</code></div>
    ${referral.contact_reason ? `<p>${safe(referral.contact_reason)}</p>` : ''}
    <p>${safe(referral.note)}</p>${warning}
    <label for="referral-text">Message</label>
    <textarea id="referral-text" rows="11" autocomplete="off" spellcheck="false">${safe(message)}</textarea>
    <div class="copy-row"><span id="copy-status" role="status">Edits clear when you leave this job.</span>
      <button type="button" class="button dark" data-copy-referral>${icon('file')} Copy draft</button></div>
  </div>`;
}

async function loadReview(job, signal) {
  const panels = [$('#panel-evidence'), $('#panel-referral')];
  $('#review-summary').replaceChildren();
  for (const panel of panels) panel.innerHTML = '<p class="review-wait" role="status">Reading saved evidence…</p>';
  try {
    const data = await getJSON(root + '/' + encodeURIComponent(job.id) + '/review', {signal, cache:'no-store'});
    if (signal.aborted || job !== detailJob) return;
    if (data.job_id !== job.id) throw new Error('Job changed');
    $('#availability').innerHTML = availabilityHTML(data.availability);
    $('#review-summary').innerHTML = reviewSummary(data.review);
    panels[0].innerHTML = evidenceHTML(job, data.review);
    panels[1].innerHTML = referralHTML(job, data.referral);
  } catch (error) {
    if (signal.aborted || job !== detailJob) return;
    $('#availability').textContent = 'Check availability on the employer page.';
    const message = error.status === 403 ? 'Open your private workspace for job review.' : 'Review could not load.';
    for (const panel of [...panels, $('#review-summary')]) {
      panel.innerHTML = `<p class="review-wait" role="status">${message} <button type="button" class="text-button" data-review-retry>Try again</button></p>`;
    }
  }
}

// Step through the current result page without growing browser history.
function paintJobPager() {
  const pager = $('#job-pager');
  if (!pager) return;
  const index = listJobs.findIndex(job => job.id === state.job);
  pager.innerHTML = index < 0 || listJobs.length < 2 ? '' : `
    <span aria-label="Position on this page">${index + 1} / ${listJobs.length}</span>
    <button type="button" class="icon-button" data-step="-1" aria-label="Previous job" title="Previous job (Alt + ↑)"
      aria-keyshortcuts="Alt+ArrowUp" ${index ? '' : 'disabled'}>${icon('chev')}</button>
    <button type="button" class="icon-button" data-step="1" aria-label="Next job" title="Next job (Alt + ↓)"
      aria-keyshortcuts="Alt+ArrowDown" ${index === listJobs.length - 1 ? 'disabled' : ''}>${icon('chev')}</button>`;
}

$('#detail').addEventListener('click', event => {
  const step = event.target.closest('button[data-step]');
  if (!step || step.disabled) return;
  const index = listJobs.findIndex(job => job.id === state.job);
  const target = listJobs[index + Number(step.dataset.step)];
  if (!target || index === -1) return;
  state = {...state, job: target.id};
  history.replaceState(history.state, '', urlFor(state));
  render({focus:true});
});

$('#detail').addEventListener('keydown', event => {
  if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing ||
      event.target.closest('textarea,input,select,[contenteditable]')) return;
  const step = {ArrowUp:-1, ArrowDown:1}[event.key];
  if (typeof step !== 'number') return;
  event.preventDefault();
  $('#job-pager [data-step="' + step + '"]')?.click();
});

$('#cards').addEventListener('keydown', event => {
  if (!event.target.matches('h3 a[data-job]') || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  const offset = {ArrowUp:-1, ArrowDown:1}[event.key];
  if (typeof offset !== 'number') return;
  const titles = [...document.querySelectorAll('#cards h3 a[data-job]')];
  event.preventDefault();
  titles[titles.indexOf(event.target) + offset]?.focus();
});
