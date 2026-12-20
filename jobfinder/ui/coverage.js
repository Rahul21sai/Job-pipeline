(() => {
  const byId = id => document.getElementById(id);
  const check = byId('check'), search = byId('query'), india = byId('india'), sort = byId('sort');
  search.value = (new URLSearchParams(location.search).get('q') || '').slice(0, 150);
  const original = byId('original');
  const labels = {jobs:'Complete with jobs', empty:'Empty', partial:'Partial', failed:'Failed',
    unsupported:'Unsupported', unchecked:'Unchecked'};
  const dates = new Intl.DateTimeFormat(undefined, {month:'short', day:'numeric', hour:'numeric', minute:'2-digit'});
  const numbers = new Intl.NumberFormat();
  let report, filter = 'all', poll, loading = false;
  const el = (tag, text, css) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (css) node.className = css;
    return node;
  };
  const observed = row => ['jobs', 'partial', 'empty'].includes(row.state);
  const hasJobs = row => observed(row) && row.jobs > 0;
  const ageWarning = (value, interval) => {
    const age = Date.now() - Date.parse(value);
    if (age < -300000) return 'Check system clock';
    if (age >= 86400000) return 'Over 24 hours ago';
    return interval && age > (interval + 5) * 60000 ? 'Older than the scheduled interval' : '';
  };

  function table(container, rows, feeds = false) {
    if (!rows.length) {
      byId(container).replaceChildren(el('p', report.targets.length
        ? 'No boards match these filters.' : 'No employer boards configured.', 'empty-result'));
      return;
    }
    const table = byId('results').content.firstElementChild.cloneNode(true);
    table.setAttribute('aria-label', feeds ? 'Search feed results' : 'Employer board results');
    if (feeds) table.querySelector('th').textContent = 'Feed';
    const body = table.querySelector('tbody');
    for (const row of rows) {
      const tr = el('tr');
      const source = el('th');
      source.scope = 'row';
      const name = row.company || row.name || row.id;
      if (hasJobs(row) && !feeds) {
        const link = el('a', name);
        link.href = '/jobs?view=all&q=' + encodeURIComponent(name.slice(0, 150));
        link.title = 'Search All jobs for ' + name;
        source.append(link);
      } else source.textContent = name;
      if (row.id && row.id !== name) source.append(el('small', row.id));

      const state = Object.hasOwn(labels, row.state) ? row.state : 'unchecked';
      const result = el('td', undefined, 'result');
      result.append(el('span', labels[state], 'outcome ' + state));
      if (row.detail) result.append(el('small', row.detail));
      tr.append(source, result);
      for (const [field, title] of [['jobs', 'Jobs'], ['india', 'In India']]) {
        const amount = row[field];
        const known = observed(row) && Number.isInteger(amount) && (amount > 0 || state !== 'partial');
        const cell = el('td', known ? numbers.format(amount) : '—', 'count');
        cell.dataset.label = title;
        if (!known) cell.setAttribute('aria-label', 'Unknown');
        tr.append(cell);
      }
      const when = el('td', undefined, 'time');
      if (row.checked_at && Number.isFinite(Date.parse(row.checked_at))) {
        const time = el('time', dates.format(new Date(row.checked_at)));
        time.dateTime = row.checked_at;
        time.title = new Date(row.checked_at).toLocaleString();
        when.append(time);
        const warning = ageWarning(row.checked_at, report.interval_minutes);
        if (warning) when.append(el('small', warning, 'late'));
      } else when.textContent = 'No check recorded';
      tr.append(when);
      body.append(tr);
    }
    byId(container).replaceChildren(table);
  }

  function scopedBoards() {
    return original.checked ? report.targets.filter(row => row.original === true) : report.targets;
  }

  function filterBoards() {
    const targets = scopedBoards();
    const query = search.value.toLowerCase().trim();
    const rows = targets.filter(row => (filter === 'all' || row.state === filter)
      && (!india.checked || (hasJobs(row) && row.india > 0))
      && [row.company, row.provider, row.id].some(field => (field || '').toLowerCase().includes(query)));
    rows.sort((a, b) => {
      const key = sort.value;
      const diff = key === 'provider' ? a.provider.localeCompare(b.provider)
        : key === 'name' ? 0 : (observed(b) ? b[key] : -1) - (observed(a) ? a[key] : -1);
      return diff || a.company.localeCompare(b.company);
    });
    for (const button of byId('states').children) {
      button.setAttribute('aria-pressed', button.dataset.state === filter);
    }
    byId('reset').hidden = !query && !india.checked && !original.checked && filter === 'all';
    byId('shown').textContent = numbers.format(rows.length) + ' of ' + numbers.format(targets.length) + ' boards';
    table('boards', rows);
  }

  const scope = byId('match-scope');
  function renderMatches(matches) {
    byId('company-matches').hidden = matches === undefined;
    const message = byId('match-status');
    for (const option of scope.options) {
      const size = matches?.[option.value]?.[0]?.total;
      const label = option.value === 'all' ? 'All company records' : 'Careers pages only';
      option.textContent = Number.isInteger(size) ? label + ' (' + numbers.format(size) + ')' : label;
    }
    const rows = matches?.[scope.value] || [];
    scope.disabled = byId('match-table').hidden = !rows.length;
    message.hidden = rows.length > 1;
    message.textContent = rows.length ? 'The original group breakdown is unavailable for this register.'
      : 'Company counts are unavailable. Check again after the public page index and job catalog are ready.';
    const body = byId('match-rows');
    body.replaceChildren();
    for (const row of rows) {
      const tr = el('tr');
      const label = el('th', row.group);
      label.scope = 'row';
      tr.append(label);
      for (const [key, title] of [['total','Records'], ['matched','Matched'], ['unmatched','Unmatched']]) {
        const cell = el('td', numbers.format(row[key]), 'count ' + key);
        cell.dataset.label = title;
        tr.append(cell);
      }
      const when = el('td', '—', 'time');
      if (Number.isFinite(Date.parse(row.last_seen))) {
        const time = el('time', dates.format(new Date(row.last_seen)));
        time.dateTime = row.last_seen;
        when.replaceChildren(time);
      }
      tr.append(when);
      body.append(tr);
    }
  }

  function renderPages(info) {
    byId('watch-setup').hidden = !info || info.interval_minutes !== null;
    byId('watch-enable').hidden = info?.enabled !== false;
    byId('page-checks').hidden = !info || !(info.total || info.progress);
    if (!info) return;
    const display = n => numbers.format(n || 0);
    const statuses = info.results || {};
    byId('watch-summary').textContent = info.total ?
      display(info.companies) + ' company records · ' + display(info.total) + ' URLs reviewed · ' +
      display(info.pages) + ' searchable pages · ' + display(info.leads) + ' potential posting links before deduplication against jobs' : '';
    byId('watch-reach').textContent = info.companies && Number.isInteger(info.additional_read) ?
      'Of ' + display(info.companies - info.connected) + ' companies without a linked board, ' +
      display(info.additional_read) + ' had readable sites, ' +
      (Number.isInteger(info.additional_searchable) ? display(info.additional_searchable) + ' had searchable text, ' : '') +
      'and ' + display(info.additional_leads) +
      ' had possible posting links. Check each link for availability.' : '';
    const attempts = info.attempts;
    byId('watch-receipt').textContent = info.results ?
      (attempts ? display(attempts.checked) + ' checked · ' + display(attempts.deferred) +
        ' on cooldown · ' + display(attempts.manual) + ' manual-only. Latest results include saved checks. ' : '') +
      display(statuses.read) + ' readable links · ' + display(statuses.board) + ' direct boards · ' +
      display(statuses.restricted) + ' access limited · ' + display(statuses.manual) + ' manual · ' +
      display(statuses.unavailable) + ' unavailable. Restricted sites are checked less often.' : '';
    const details = info.verification;
    byId('verified-jobs').textContent = details?.state ? (
      (Number.isInteger(details.verified) ? display(details.verified) + ' verified postings from ' +
        display(details.employers) + ' employers · ' : '') +
      ({imported:'Saved to the job catalog',checking:'Checking posting details',failed:'Verification interrupted',
        queued:'Waiting for the current scan to finish',deferred:'Verification deferred',ready:'Ready to save'}[details.state] || '')
    ) : '';
    const crawl = info.crawler;
    byId('pilot-openings').hidden = !crawl?.pilot;
    if (crawl?.state) {
      byId('verified-jobs').textContent += ['complete', 'partial'].includes(crawl.state)
        ? ' · Crawl4AI extracted ' + display(crawl.css) + ' pages, rendered ' + display(crawl.browser) +
          ' of ' + display(crawl.browser_attempted) + ' browser attempts and found ' + display(crawl.leads) +
          ' candidate links.' + (Number.isInteger(details?.rendered_verified)
            ? ' ' + display(details.rendered_verified) + ' additional postings verified.' : '') +
          (crawl.state === 'partial' ? ' Partial check. ' + display(crawl.browser_incomplete) + ' renders incomplete.' : '')
        : ' · Crawl4AI ' + (crawl.state === 'failed' ? 'interrupted. Previous results retained.' : crawl.state);
    }
    const progress = info.progress;
    const text = progress?.state === 'running'
      ? 'Checking ' + display(progress.checked) + ' of ' + display(progress.total) + ' URLs'
      : progress?.state === 'indexing' ? 'Updating search results'
      : progress?.state === 'paused' ? 'Page check paused'
      : progress?.state === 'failed' ? 'Page check interrupted. Previous results are still available.'
      : info.finished_at ? 'Last updated ' + dates.format(new Date(info.finished_at)) : '';
    byId('watch-update').textContent = text + (info.interval_minutes
      ? ' · Every ' + info.interval_minutes + ' min' : ' · Page checks paused');
  }

  function renderOutcomes(data, interval) {
    const panel = byId('coverage-outcomes');
    panel.hidden = true;
    if (!data || !Number.isFinite(Date.parse(data.checked_at))) return;
    const stamp = byId('outcome-date'), warning = ageWarning(data.checked_at, interval);
    stamp.dateTime = data.checked_at;
    stamp.textContent = dates.format(new Date(data.checked_at)) + (warning ? ' · ' + warning : '');
    stamp.classList.toggle('late', Boolean(warning));
    byId('outcome-total').textContent = numbers.format(data.matched) + ' of ' + numbers.format(data.companies);
    const changes = byId('outcome-change');
    changes.hidden = !data.compared;
    changes.textContent = data.compared ? 'Since the previous scan, ' + numbers.format(data.recovered)
      + ' gained matches and ' + numbers.format(data.regressed) + ' lost all matches.' : '';
    const gaps = byId('outcome-gaps');
    gaps.replaceChildren();
    for (const gap of data.top_gaps || []) {
      const item = el('li');
      item.append(el('strong', numbers.format(gap.count)), gap.reason);
      gaps.append(item);
    }
    byId('outcome-reasons').hidden = !gaps.childElementCount;
    panel.hidden = false;
  }

  function render(data) {
    renderOutcomes(data.outcomes, data.interval_minutes);
    renderPages(data.page_checks);
    renderMatches(data.company_matches);
    report = data;
    const {finished_at, targets, feeds = []} = data;
    const warning = ageWarning(finished_at, data.interval_minutes);
    const date = Date.parse(finished_at);
    const stamp = byId('checked');
    stamp.textContent = Number.isFinite(date)
      ? 'Last check finished ' + dates.format(new Date(date)) + (warning ? ' · ' + warning : '')
      : 'No completed check yet';
    const interval = data.interval_minutes;
    if (interval === null || (Number.isInteger(interval) && interval > 0)) {
      const schedule = el('a', interval ? 'Every ' + interval + ' min' : 'Schedule paused');
      schedule.href = '/collection';
      stamp.append(' · ', schedule);
      if (interval && !data.running && Number.isFinite(Date.parse(data.next_run_at))) {
        stamp.append(' · Next due ' + dates.format(new Date(data.next_run_at)));
      }
    }
    const overdue = interval && !data.running && Date.now() > Date.parse(data.next_run_at) + 60000;
    if (overdue) stamp.append(' · Check overdue');
    const offline = data.workers && ['supervisor', 'collector', 'monitor'].filter(key => !data.workers[key]);
    if (offline) {
      stamp.append(!Object.keys(data.workers).length ? ' · Worker status unavailable'
        : offline.length ? ' · Offline workers — ' + offline.join(', ') : ' · Collector and preview monitor online');
    }
    stamp.classList.toggle('late', Boolean(warning || overdue || offline?.length));
    const ingestion = byId('ingestion');
    ingestion.hidden = !Number.isInteger(data.unique) || typeof data.ingested !== 'boolean';
    if (!ingestion.hidden) {
      ingestion.textContent = numbers.format(data.unique) + ' distinct postings across boards and feeds · '
        + (data.ingested ? numbers.format(data.new) + ' new in All jobs' : 'Check only, no jobs imported');
    }
    const originalCount = targets.filter(row => row.original === true).length;
    byId('original-filter').hidden = !originalCount || originalCount === targets.length;
    if (byId('original-filter').hidden) original.checked = false;
    byId('original-filter').querySelector('span').textContent = 'Original ' + numbers.format(originalCount) + ' only';
    renderBoards();
    byId('jump').hidden = byId('feeds').hidden = !feeds.length;
    if (feeds.length) table('feed-list', feeds, true);
  }

  function renderBoards() {
    const targets = scopedBoards();
    const returned = targets.filter(hasJobs);
    const local = returned.filter(row => row.india > 0);
    const summary = byId('summary');
    if (targets.length && targets.every(row => row.state === 'unchecked')) {
      summary.textContent = 'Check boards and feeds to find openings and save results to All jobs.';
    } else if (targets.length) {
      summary.replaceChildren(el('strong', numbers.format(returned.length) + ' of ' + numbers.format(targets.length)
        + ' boards returned jobs'), ' · ' + numbers.format(local.length) + ' with openings in India');
      const partial = returned.filter(row => row.state === 'partial').length;
      if (partial) summary.append(' · Includes ' + numbers.format(partial) + (partial === 1 ? ' partial check' : ' partial checks'));
    } else summary.textContent = 'No employer boards configured.';
    for (const button of byId('states').children) {
      const key = button.dataset.state;
      const count = key === 'all' ? targets.length : targets.filter(row => row.state === key).length;
      button.querySelector('span').textContent = numbers.format(count);
    }
    filterBoards();
  }

  function message(problem = '') {
    byId('problem').textContent = problem;
    byId('notice').hidden = !problem;
  }

  async function refresh(start = false) {
    if (loading || (start && report?.running)) return;
    loading = true;
    clearTimeout(poll);
    check.disabled = true;
    byId('retry').disabled = true;
    const progress = byId('progress');
    if (start) progress.textContent = 'Starting the check…';
    try {
      let conflict = false;
      if (start) {
        const reply = await fetch('/api/coverage', {method:'POST', headers:{'X-RoleTrail':'local'}});
        conflict = reply.status === 409;
        if (!reply.ok && !conflict) throw Error('start');
      }
      const response = await fetch('/api/coverage');
      if (!response.ok) throw Error('load');
      const data = await response.json();
      if (!Array.isArray(data.targets)) throw Error('load');
      const wasRunning = report?.running || start;
      // Keep the current rows and keyboard focus while an update runs.
      if (!report || !data.running || data.finished_at !== report.finished_at ||
          data.running !== report.running || JSON.stringify(report.workers) !== JSON.stringify(data.workers)) render(data);
      else {
        renderPages(data.page_checks);
        if (data.company_matches) renderMatches(data.company_matches);
      }
      report = data;
      byId('report').hidden = false;
      const problem = data.error || (conflict && !data.running ? 'Another scan is using the workspace. Try again shortly.' : '');
      message(problem);
      progress.textContent = data.running ? 'Checking sources and saving openings. You can leave this page.'
        : wasRunning && !problem && data.finished_at ? 'Check finished.' : '';
      if (data.running || (data.company_matches === null && data.page_checks?.companies))
        poll = setTimeout(() => { if (!document.hidden) refresh(); }, data.running ? 4000 : 15000);
      else if (['running','indexing'].includes(data.page_checks?.progress?.state) || data.page_checks?.verification?.state === 'checking') {
        poll = setTimeout(() => { if (!document.hidden) refresh(); }, 30000);
      } else if (data.interval_minutes) {
        poll = setTimeout(() => { if (!document.hidden) refresh(); }, 60000);
      }
      check.disabled = Boolean(data.running);
      check.querySelector('span').textContent = data.running ? 'Checking…' : 'Check boards and feeds';
    } catch (error) {
      if (!report) byId('checked').textContent = 'Status unavailable';
      poll = setTimeout(() => { if (!document.hidden) refresh(); }, 30000);
      progress.textContent = '';
      check.querySelector('span').textContent = 'Check boards and feeds';
      message(error.message === 'start' ? 'Could not start the check. Reload status and try again.'
        : 'Could not load source health.' + (report ? ' Showing the previous results.' : ''));
    } finally {
      loading = false;
      byId('retry').disabled = false;
    }
  }

  for (const [state, label] of Object.entries({all:'All', ...labels})) {
    const button = el('button', label + ' ');
    button.type = 'button';
    button.dataset.state = state;
    button.append(el('span'));
    button.onclick = () => { filter = state; filterBoards(); };
    byId('states').append(button);
  }
  let debounce;
  search.oninput = () => { clearTimeout(debounce); debounce = setTimeout(filterBoards, 180); };
  india.onchange = sort.onchange = filterBoards;
  scope.onchange = () => renderMatches(report?.company_matches);
  original.onchange = renderBoards;
  byId('reset').onclick = () => {
    filter = 'all';
    search.value = '';
    india.checked = false;
    original.checked = false;
    renderBoards();
    search.focus();
  };
  check.onclick = () => refresh(true);
  byId('retry').onclick = () => refresh();
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refresh();
  });
  refresh();
})();
