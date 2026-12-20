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
  const filters = new URLSearchParams(location.search);
  let request, retryTimer;
  const date = s => new Date(s).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
  function entry(job) {
    const li=make('li'), body=make('div'), actions=make('div','','actions');
    const posting = make('a', 'View posting ↗');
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
  async function load(initial = null, attempt = 0) {
    clearTimeout(retryTimer);
    retryTimer = null;
    request?.abort();
    const controller=request=new AbortController();
    const scope = filters.get('scope') || 'all';
    find('#query').value = filters.get('q') || '';
    find('#india').checked = filters.get('india') === 'true';
    find('#early').checked = filters.get('early') === 'true';
    find('#posted').value = filters.get('posted_days') || '0';
    const notes = [];
    if (find('#early').checked) notes.push('Early-career titles include internships, trainees, junior roles and level I. Check the experience requirement.');
    if (find('#posted').value !== '0') notes.push('Dates use the publisher’s calendar date and today in India. Undated roles are hidden.');
    find('#filter-note').textContent = notes.join(' ');
    find('#filter-note').hidden = !notes.length;
    find('#reset').hidden = !(filters.get('employer') || filters.get('q') || find('#india').checked || notes.length || scope !== 'all');
    find('#selected').textContent = filters.get('employer') || '';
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
        if (controller === request && !document.hidden) load(null, attempt + 1);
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
  find('#india').onchange=e=>{filters.set('india',String(e.target.checked));change(0);};
  find('#early').onchange=e=>{filters.set('early',String(e.target.checked));change(0);};
  find('#posted').onchange=e=>{filters.set('posted_days',e.target.value);change(0);};
  find('#retry').onclick=()=>load();
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && retryTimer !== null) load();
  });
  window.addEventListener('popstate',()=>location.reload());
  let initial;
  try {
    if (root.dataset.initial) initial = JSON.parse(root.dataset.initial);
  } catch { /* Fall back to a fresh search if the embedded response is incomplete. */ }
  delete root.dataset.initial;
  load(initial);
})();
