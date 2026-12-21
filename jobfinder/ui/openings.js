(() => {
  const root = document.querySelector('#finder'), find = selector => root.querySelector(selector);
  const names = {all:'All openings', companies:'Your company list', details:'Verified job pages', boards:'Employer boards', feeds:'Job portals'};
  const count = n => (n || 0).toLocaleString();
  const make = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  let filters = new URLSearchParams(location.search);
  const filterKey = 'roletrail-openings-filters-v1';
  // Persist only this view's filters. The query covers role, company and location,
  // while an exact employer can also arrive from a company-list link.
  function preference(params, query = params.get('q') || '') {
    const next = new URLSearchParams(), employer = params.get('employer') || '';
    const scope = params.get('scope') || 'all', days = params.get('posted_days') || '0';
    if (query.length > 160 || employer.length > 220 || !['0','1','7','20'].includes(days) ||
        !['all','companies','details','boards','feeds','pilot'].includes(scope)) return '';
    if (query.trim()) next.set('q',query.trim());
    if (employer) next.set('employer',employer);
    if (scope !== 'all') next.set('scope',scope);
    for (const flag of ['india','early']) {
      if (params.get(flag) === 'true') next.set(flag,'true');
    }
    if (days !== '0') next.set('posted_days',days);
    return next.toString();
  }
  let saved = '', storageError = '';
  try {
    const stored = localStorage.getItem(filterKey);
    if (stored && stored.length < 5000) saved = preference(new URLSearchParams(stored));
  } catch { /* Local storage is optional. Search always works without it. */ }
  // A bookmarked or shared URL always wins, even if it explicitly selects all jobs.
  const restoring = !location.search && !!saved;
  if (restoring) {
    filters = new URLSearchParams(saved);
    history.replaceState(null,'','/openings?' + saved);
  }
  function showPreference() {
    const draft = preference(filters, find('#query').value), current = saved && draft === saved;
    const save = find('#save-filters'), reset = find('#reset'), apply = find('#apply-saved');
    save.hidden = false;
    save.disabled = !draft || !!current;
    save.textContent = current ? 'Filters saved' : saved ? 'Update saved filters' : 'Save filters';
    reset.hidden = !(saved || draft || preference(filters));
    reset.textContent = saved ? 'Clear filters and saved search' : 'Clear filters';
    const args = new URLSearchParams(saved);
    const dateOption = Array.from(find('#posted').options).find(option => option.value === args.get('posted_days'));
    const summary = [args.get('q'), args.get('employer'), names[args.get('scope')] ||
      (args.get('scope') === 'pilot' ? 'Pilot companies' : ''), args.has('india') && 'India locations',
      args.has('early') && 'Early-career titles', dateOption?.textContent].filter(Boolean).join(' · ');
    find('#saved-filters').hidden = !saved && !storageError;
    find('#save-message').textContent = storageError || (saved ? 'Saved in this browser · ' + summary : '');
    apply.hidden = !saved || !!current;
    apply.href = '/openings?' + saved;
  }
  let request, retryTimer, refreshTimer, refreshAt = 0;
  const refreshDelay = 120000;
  function refreshIfDue() {
    if (document.hidden || !refreshAt || Date.now() < refreshAt) return;
    // Leave a keyboard user's focused result in place until they move on.
    if (find('#results').contains(document.activeElement)) {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(refreshIfDue, 30000);
      return;
    }
    load(null, 0, true);
  }
  const date = s => new Date(s).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
  function entry(job) {
    const li=make('li'), body=make('div'), actions=make('div','','actions');
    const inlineRole = (job.url || '').includes(':~:text=');
    const posting = make('a', inlineRole ? 'View on careers page ↗' : 'View posting ↗');
    if (inlineRole) posting.title = 'If your browser opens at the top of the careers page, search for the job title.';
    if (/^https:\/\//.test(job.url)) posting.href = job.url;
    posting.target = '_blank';
    posting.rel = 'noopener noreferrer';
    actions.append(posting);
    const heading = make('h3'), title = posting.cloneNode(false);
    title.textContent = job.title;
    heading.append(title);
    body.append(make('div', job.company + ' · ' + job.source, 'meta'), heading, make('p',job.location || 'Location not listed'));
    const posted = job.posted_at && /^\d{4}-\d{2}-\d{2}/.test(job.posted_at) ? 'Posted ' + job.posted_at.slice(0,10) + ' · ' : '';
    body.append(make('small', posted + 'First seen ' + date(job.first_seen) + ' · Last seen ' + date(job.last_seen)));
    li.append(body,actions);
    return li;
  }
  function change(offset) {
    filters.set('offset', String(offset));
    history.pushState(null,'','/openings?' + filters);
    load();
  }
  async function load(initial = null, attempt = 0, background = false) {
    clearTimeout(refreshTimer);
    refreshAt = 0;
    clearTimeout(retryTimer);
    retryTimer = null;
    request?.abort();
    const controller=request=new AbortController();
    const scope = filters.get('scope') || 'all';
    // Refresh the applied search without overwriting an unsubmitted draft.
    if (!background) find('#query').value = filters.get('q') || '';
    find('#india').checked = filters.get('india') === 'true';
    find('#early').checked = filters.get('early') === 'true';
    find('#posted').value = filters.get('posted_days') || '0';
    const notes = [];
    if (find('#early').checked) notes.push('Early-career titles include internships, trainees, junior roles and level I. Check the experience requirement.');
    if (find('#posted').value !== '0') notes.push('Dates use the publisher’s calendar date and today in India. Undated roles are hidden.');
    find('#filter-note').textContent = notes.join(' ');
    find('#filter-note').hidden = !notes.length;
    find('#selected').hidden = !filters.get('employer');
    find('#selected').textContent = filters.get('employer') || '';
    showPreference();
    const results = find('#results'), hasRows = !!results.querySelector('li');
    results.setAttribute('aria-busy', 'true');
    find('#total').textContent = hasRows ? 'Updating… Showing saved results.' : 'Preparing the local job list…';
    find('#error').hidden = find('.empty').hidden = find('.pager').hidden = true;
    find('#reload').href = '/openings?' + filters;
    const failed = message => {
      find('#reason').textContent = message + (hasRows ? ' Showing previous results.' : '');
      find('#total').textContent = '';
      find('#error').hidden = false;
      results.removeAttribute('aria-busy');
    };
    // A scan, import or dashboard restart can outlast the short initial retries.
    // Leave the visible page able to recover without another click. A filter
    // change cancels the old retry as well as the old network request.
    const retryLater = delay => {
      retryTimer = setTimeout(() => {
        if (controller === request && !document.hidden) load(null, attempt + 1, true);
      }, delay);
    };
    const timer = setTimeout(() => {
      if (controller !== request) return;
      controller.abort();
      failed('The search took too long. Retrying automatically.');
      retryLater(15000);
    }, 15000);
    try {
      let data = initial;
      if (!data) {
        const response=await fetch('/api/openings?' + filters, {
          signal:controller.signal, cache:'no-store', headers:{'X-RoleTrail-Preview':'1'}
        });
        if (controller.signal.aborted || controller !== request) return;
        if (response.status === 503) {
          if (attempt < 3) {
            find('#total').textContent = hasRows ? 'Refreshing saved results…' : 'Building the job list. Retrying automatically…';
          } else {
            failed('The job catalog is busy. Retrying automatically in 30 seconds.');
          }
          retryLater(attempt < 3 ? 3000 : 30000);
          return;
        }
        if (!response.ok) throw Error();
        data=await response.json();
      }
      if (controller.signal.aborted || controller !== request) return;
      const cards = data.items.map(entry);
      if (data.pilot_size || scope === 'pilot') names.pilot = 'Pilot companies';
      if (scope === 'pilot') {
        find('#filter-note').textContent = [...notes, 'Recent jobs for the pilot companies from all sources, including employer boards.'].join(' ');
        find('#filter-note').hidden = false;
      }
      find('#reach').textContent=count(data.with_jobs)+' of '+count(data.employers)+' company records matched recent listings across all sources.';
      find('#heading').textContent=names[scope];
      find('.choices').replaceChildren();
      for (const [id,label] of Object.entries(names)) {
        const a=make('a',label), args=new URLSearchParams(filters);
        args.set('scope',id);args.delete('offset');
        a.href='/openings?'+args;
        a.append(make('span', count(data.groups[id])));
        if (scope===id) a.setAttribute('aria-current','page');
        a.onclick=e=>{ if(!e.metaKey&&!e.ctrlKey&&!e.shiftKey){e.preventDefault(); filters.set('scope',id); change(0);} };
        find('.choices').append(a);
      }
      find('#total').textContent=data.count ? count(data.offset+1)+'–'+count(data.offset+data.items.length)+' of '+count(data.count) : '0 openings';
      if (data.refreshing) {
        find('#total').textContent += ' · Saved results. Refreshing automatically…';
        retryLater(10000);
      } else if (data.sample) {
        retryLater(10000);
      } else {
        refreshAt = Date.now() + refreshDelay;
        refreshTimer = setTimeout(refreshIfDue, refreshDelay);
      }
      if (data.sample) {
        find('#reach').textContent = 'Showing a sample of recent listings while the full catalog loads.';
        find('#total').textContent = data.count ? 'Recent listings · Loading all results…' : 'Checking the full catalog…';
        for (const badge of find('.choices').querySelectorAll('span')) badge.hidden = true;
      }
      results.replaceChildren(...cards);
      find('.empty').hidden=!!data.count || !!data.sample;
      find('.pager').hidden=!!data.sample || data.count<=data.limit;
      for (const [selector,delta] of [['#next',data.limit],['#previous',-data.limit]]) {
        const button=find(selector), target=data.offset+delta;
        button.disabled=target<0||target>=data.count;
        button.onclick=()=>{change(target);find('#heading').scrollIntoView();};
      }
    } catch (error) {
      if (!controller.signal.aborted && controller === request) {
        failed('Could not load openings. Retrying automatically in 30 seconds.');
        retryLater(30000);
      }
    } finally {
      clearTimeout(timer);
      if (controller === request) results.removeAttribute('aria-busy');
    }
  }
  find('#lookup').onsubmit=e=>{e.preventDefault();filters.set('q',find('#query').value.trim());change(0);};
  find('#query').oninput = showPreference;
  find('#save-filters').onclick = () => {
    const query = find('#query').value.trim(), next = preference(filters,query);
    if (!next) return;
    try {
      localStorage.setItem(filterKey,next);
      saved = next;
      storageError = '';
    } catch {
      storageError = 'This browser could not save the filters. You can bookmark the search URL.';
    }
    if (query !== (filters.get('q') || '')) {
      filters.set('q',query);
      change(0);
    } else showPreference();
  };
  find('#reset').onclick = () => {
    storageError = '';
    if (saved) {
      try {
        localStorage.removeItem(filterKey);
        saved = '';
      } catch {
        storageError = 'Filters cleared for this visit. This browser could not remove the saved search.';
      }
    }
    filters = new URLSearchParams();
    history.pushState(null,'',saved ? '/openings?scope=all' : '/openings');
    load();
    find('#query').focus();
  };
  find('#india').onchange=e=>{filters.set('india',String(e.target.checked));change(0);};
  find('#early').onchange=e=>{filters.set('early',String(e.target.checked));change(0);};
  find('#posted').onchange=e=>{filters.set('posted_days',e.target.value);change(0);};
  find('#retry').onclick=()=>load();
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    if (retryTimer !== null) load(null, 0, true);
    else refreshIfDue();
  });
  window.addEventListener('pageshow', refreshIfDue);
  window.addEventListener('popstate',()=>location.reload());
  let initial;
  try {
    if (root.dataset.initial) initial = JSON.parse(root.dataset.initial);
  } catch { /* Fall back to a fresh search if the embedded response is incomplete. */ }
  delete root.dataset.initial;
  // The embedded first page belongs to the URL that reached the server.
  // A restored preference needs fresh results. Keep the first paint until they arrive.
  load(restoring ? null : initial);
})();
