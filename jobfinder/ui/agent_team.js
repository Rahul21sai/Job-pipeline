'use strict';

(() => {
  const labels = {
    ready: 'Ready', needs_input: 'Needs input', waiting: 'Waiting', running: 'Running',
    completed: 'Completed', review: 'Review', blocked: 'Blocked', failed: 'Failed',
  };
  const manager = $('#manager-run');
  const cards = $('#agent-cards');
  const result = $('#team-result');
  const retry = $('#team-run-retry');
  const screening = $('#screening-form');
  const question = $('#screening-question');
  const useAI = $('#screening-ai');
  const answer = $('#screening-answer');
  const excerpt = $('#screening-excerpt');
  const copy = $('#screening-copy');
  let team;
  let loading;
  let running = false;
  let retryTask;
  const inFlight = new Map();

  function statusLabel(status) {
    return labels[status] || 'Check status';
  }

  function taskKey(agent, job) {
    return 'roletrail-team-run:' + JSON.stringify([agent, job]);
  }

  function requestID(key) {
    let saved = inFlight.get(key);
    try { saved = saved || sessionStorage.getItem(key); } catch { /* Private browsing. */ }
    if (saved) return saved;
    const id = crypto.randomUUID();
    inFlight.set(key, id);
    try { sessionStorage.setItem(key, id); } catch { /* Retain it in this tab. */ }
    return id;
  }

  function finishRequest(key) {
    inFlight.delete(key);
    try { sessionStorage.removeItem(key); } catch { /* No browser storage. */ }
  }

  function setBusy(value) {
    running = value;
    manager.disabled = value || !team?.recommended;
    $('#manager-cycle').disabled = value || !team;
    $('#team-reload').disabled = value;
    for (const button of cards.querySelectorAll('button')) button.disabled = value;
    for (const control of screening.elements) control.disabled = value;
    retry.disabled = value;
    $('#team-refresh').disabled = value;
  }

  function workspaceLink(href, label) {
    const safe = localURL(href);
    if (!safe) return null;
    const link = textNode('a', label);
    link.href = safe;
    return link;
  }

  const filter = $('#specialist-filter');
  function filterCards() {
    const states = {attention:['needs_input','waiting','review','blocked','failed'], failed:['blocked','failed']};
    const wanted = states[filter.value] || [filter.value];
    let count = 0;
    for (const row of cards.children) {
      row.hidden = filter.value !== 'all' && !wanted.includes(row.querySelector('[data-status]').dataset.status);
      if (!row.hidden) count++;
    }
    $('#team-columns').hidden = !count;
    $('#team-empty').hidden = count > 0 || !team;
    $('#team-empty').textContent = 'No specialists match that status.';
  }
  filter.addEventListener('change', filterCards);

  function renderCards(agents) {
    cards.replaceChildren(...agents.map(agent => {
      const item = document.createElement('li');
      item.dataset.agent = agent.id;
      const header = textNode('div', '', 'card-header');
      const status = textNode('span', statusLabel(agent.status), 'team-status');
      status.dataset.status = agent.status;
      header.append(textNode('h3', agent.name), textNode('p', agent.description));
      item.append(header, status, textNode('p', agent.detail || 'No current task', 'card-detail'));
      const actions = textNode('div', '', 'card-actions');
      if (agent.status === 'ready') {
        const run = textNode('button', agent.action, 'button secondary');
        run.type = 'button';
        run.dataset.run = agent.id;
        actions.append(run);
      }
      let href = agent.href;
      let label = 'Open workspace';
      if (agent.status !== 'ready' && href === '/jobs') {
        href = '/agent#job-query';
        label = 'Choose a job';
      } else if (href === '/collection') {
        label = agent.status === 'needs_input' ? 'Set up sources' : 'View schedule';
      }
      const link = workspaceLink(href, label);
      if (link) {
        link.setAttribute('aria-label', link.textContent + ' · ' + agent.name);
        actions.append(link);
      }
      item.append(actions);
      return item;
    }));
  }

  function renderHistory(history, agents) {
    const empty = $('#history-empty');
    empty.hidden = Boolean(history.length);
    empty.textContent = 'Delegated tasks will appear here.';
    $('#team-receipts').replaceChildren(...history.map(receipt => {
      const item = document.createElement('li');
      const who = agents.find(agent => agent.id === receipt.agent)?.name || receipt.agent;
      const meta = textNode('div', '', 'receipt-meta');
      meta.append(textNode('strong', who), textNode('span', statusLabel(receipt.status), 'team-status'));
      if (receipt.requested_by === 'manager') meta.append(textNode('span', 'Via manager', 'help'));
      const date = new Date(receipt.created_at);
      if (Number.isFinite(date.getTime())) {
        const stamp = textNode('time', date.toLocaleString(undefined, {dateStyle: 'short', timeStyle: 'short'}));
        stamp.dateTime = date.toISOString();
        meta.append(stamp);
      }
      item.append(meta, textNode('p', receipt.summary));
      const link = workspaceLink(receipt.href, 'Open run workspace');
      if (link) item.append(link);
      if (receipt.job) {
        const jobLink = workspaceLink(jobURL('/agent', receipt.job), 'View job workflow');
        jobLink.className = 'receipt-job';
        item.append(jobLink);
      }
      return item;
    }));
  }

  async function loadTeam() {
    loading?.abort();
    const controller = new AbortController();
    loading = controller;
    $('#team-error').hidden = true;
    $('#team-refresh').setAttribute('aria-busy', 'true');
    try {
      const url = selectedJob ? jobURL('/api/agent/team', selectedJob) : '/api/agent/team';
      const data = await getJSON(url, {signal: controller.signal});
      if (controller.signal.aborted) return;
      team = data;
      const version = data.agents.find(item => item.id === 'screening')?.version;
      if (!screening.hidden && (screening.dataset.job !== selectedJob ||
          screening.dataset.version !== String(version))) {
        screening.hidden = true;
        screening.reset();
        answer.hidden = true;
        excerpt.textContent = '';
        result.hidden = true;
        if (retryTask?.input) retryTask = null;
      }
      const recommendation = data.agents.find(agent => agent.id === data.recommended);
      $('#manager-recommendation').textContent = recommendation?.name || 'Choose a specialist';
      $('#manager-detail').textContent = recommendation ? recommendation.detail || recommendation.description : '';
      manager.textContent = recommendation?.status === 'ready' ? 'Delegate next task' : 'Review next task';
      renderCards(data.agents);
      filterCards();
      const time = new Date().toLocaleTimeString(undefined, {hour:'2-digit',minute:'2-digit',second:'2-digit'});
      $('#checked-at').textContent = 'Status checked ' + time + ' · ' + data.agents.length + ' specialists';
      renderHistory(data.history, data.agents);
    } catch (error) {
      if (controller.signal.aborted) return;
      team = null;
      cards.replaceChildren();
      filterCards();
      $('#checked-at').textContent = '';
      $('#manager-recommendation').textContent = 'Team unavailable';
      $('#manager-detail').textContent = '';
      $('#team-error-message').textContent = error.message;
      $('#team-error').hidden = false;
      $('#history-empty').textContent = $('#team-receipts').children.length ? '' : 'Run history unavailable.';
    } finally {
      if (!controller.signal.aborted) {
        $('#team-refresh').removeAttribute('aria-busy');
        setBusy(running);
      }
    }
  }

  async function dispatch(agent, job = selectedJob, input = null) {
    if (running || (!team && !retryTask)) return;
    setBusy(true);
    const key = taskKey(agent, job);
    const message = $('#team-result-message');
    const link = $('#team-result-link');
    const name = team?.agents.find(item => item.id === agent)?.name || 'Team manager';
    answer.hidden = true;
    excerpt.textContent = '';
    if (agent !== 'screening') {
      screening.reset();
      screening.hidden = true;
    }
    result.hidden = false;
    result.classList.remove('error');
    retry.hidden = true;
    setLink(link, null);
    const isCycle = agent === 'cycle';
    const steps = $('#team-steps');
    steps.replaceChildren();
    steps.hidden = true;
    message.textContent = isCycle ? 'Running the review cycle…' : name + ' is working…';
    result.focus();
    try {
      // Screening prompts and their retries stay only in this tab's memory.
      const body = input ? {...input} : {request_id: requestID(key)};
      if (!isCycle) body.agent = agent;
      if (job) body.job = job;
      const outcome = await getJSON('/api/agent/team/' + (isCycle ? 'cycle' : 'run'), {
        method: 'POST', headers: {'Content-Type': 'application/json', 'X-RoleTrail': 'local'},
        body: JSON.stringify(body),
      });
      const receipts = isCycle ? outcome.steps : [outcome];
      if (isCycle) {
        steps.replaceChildren(...receipts.map(receipt => {
          const worker = team?.agents.find(item => item.id === receipt.agent)?.name || receipt.agent;
          const step = document.createElement('li');
          step.append(textNode('strong', worker + ' · ' + statusLabel(receipt.status)), textNode('p', receipt.summary));
          return step;
        }));
        steps.hidden = !receipts.length;
      }
      message.textContent = isCycle ? outcome.stop_reason : statusLabel(outcome.status) + ' · ' + outcome.summary;
      if (outcome.answer) {
        answer.hidden = false;
        excerpt.textContent = outcome.answer;
        copy.textContent = 'Copy excerpt';
      }
      result.classList.toggle('error', receipts.some(receipt => receipt.status === 'failed'));
      setLink(link, isCycle ? outcome.next_href : outcome.href);
      if (receipts.some(receipt => receipt.status === 'running')) {
        retryTask = {agent, job, input};
        retry.hidden = false;
      } else {
        retryTask = null;
        if (!input) finishRequest(key);
      }
      await Promise.all([loadTeam(), loadState()]);
    } catch (error) {
      retryTask = {agent, job, input};
      retry.hidden = false;
      result.classList.add('error');
      message.textContent = 'Unable to confirm this run. ' + error.message;
    } finally {
      setBusy(false);
    }
  }

  cards.addEventListener('click', event => {
    const button = event.target.closest('button[data-run]');
    if (button?.dataset.run === 'screening') {
      const card = team.agents.find(agent => agent.id === 'screening');
      screening.hidden = false;
      screening.dataset.version = card.version;
      screening.dataset.job = selectedJob;
      $('#screening-source').textContent = 'Uses only approved résumé v' + card.version +
        '. Give personal details, eligibility and numeric answers yourself.';
      $('#screening-consent').hidden = !card.allow_ai;
      useAI.checked = false;
      question.focus();
      screening.scrollIntoView({block:'center'});
    } else if (button) dispatch(button.dataset.run);
  });
  screening.addEventListener('submit', event => {
    event.preventDefault();
    if (selectedJob !== screening.dataset.job) return;
    if (!question.value.trim()) return question.focus();
    const input = {question:question.value.trim(), version:Number(screening.dataset.version),
                   use_ai:useAI.checked, request_id:crypto.randomUUID()};
    useAI.checked = false;
    dispatch('screening', selectedJob, input);
  });
  screening.addEventListener('input', () => {
    if (document.activeElement === question) useAI.checked = false;
    if (retryTask?.input) {
      retryTask = null;
      retry.hidden = true;
    }
    if (!answer.hidden) result.hidden = true;
  });
  $('#screening-close').addEventListener('click', () => {
    screening.reset();
    screening.hidden = true;
    result.hidden = true;
    if (retryTask?.input) retryTask = null;
    cards.querySelector('[data-run="screening"]')?.focus();
  });
  copy.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(excerpt.textContent);
      copy.textContent = 'Copied';
    } catch {
      copy.textContent = 'Select the excerpt to copy it';
    }
  });
  manager.addEventListener('click', () => dispatch('manager'));
  $('#manager-cycle').addEventListener('click', () => dispatch('cycle'));
  retry.addEventListener('click', () => {
    if (retryTask) dispatch(retryTask.agent, retryTask.job, retryTask.input);
  });
  $('#team-refresh').addEventListener('click', loadTeam);
  $('#team-reload').addEventListener('click', loadTeam);
  window.addEventListener('pageshow', event => { if (event.persisted && !running) loadTeam(); });
  window.addEventListener('workflow-updated', loadTeam);
  loadTeam();
})();
