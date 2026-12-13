(() => {
  const byId = id => document.getElementById(id);
  const search = byId('find'), result = byId('comparison'), notice = byId('notice');
  const choices = byId('choices'), suggestions = byId('suggestions'), info = byId('search-status');
  const dialog = byId('coverage'), save = byId('save'), note = byId('watch-note');
  const settingsPath = '/api/monitor/settings';
  const el = (tag, text='', css='') => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (css) node.className = css;
    return node;
  };
  const button = (text, css, action) => {
    const node = el('button', text, css);
    node.type = 'button';
    node.onclick = action;
    return node;
  };
  const link = (label, href, css='link', external=false) => {
    const a = el('a', label, css);
    a.href = href;
    if (external) {
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
    }
    return a;
  };
  function mark(name) {
    const box = el('span');
    box.innerHTML = window.RoleTrail.employerMark(name);
    return box.firstElementChild;
  }
  function date(value, time=false) {
    if (!value) return 'Date unknown';
    if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
    return new Date(value).toLocaleString(undefined, {
      dateStyle:'medium', timeStyle:time?'short':undefined,
    });
  }
  async function get(path, options={}) {
    const response = await fetch(path, {cache:'no-store',redirect:'error',...options});
    if (!response.ok) throw new Error(String(response.status));
    return response.json();
  }
  const readNames = () => Array.from(new Set(new URLSearchParams(location.search)
    .getAll('company').map(s => s.trim()).filter(Boolean))).slice(0,4);
  let selected = readNames(), timer, lookupRequest, comparisonRequest;
  const writeParams = () => new URLSearchParams(selected.map(name => ['company',name]));
  function change(names) {
    selected = names;
    const query = writeParams().toString();
    history.pushState(null, '', '/compare'+(query?'?'+query:''));
    search.value = '';
    update();
    search.focus({preventScroll:true});
  }
  function hideChoices() {
    if (selected.length) choices.hidden = true;
  }
  async function findEmployers() {
    lookupRequest?.abort();
    const controller = lookupRequest = new AbortController();
    choices.hidden = false;
    byId('hide').hidden = !selected.length;
    suggestions.replaceChildren();
    info.textContent = 'Finding employers…';
    try {
      const data = await get('/api/compare/search?'+new URLSearchParams({q:search.value.trim()}),
        {signal:controller.signal});
      if (controller.signal.aborted) return;
      byId('choices-title').textContent = 'Choose employers · '+data.total.toLocaleString();
      info.textContent = data.total ? '' : 'No matches. Try another company or job title.';
      if (data.total > data.choices.length) info.textContent = 'Showing the first '+data.choices.length+' results. Type to narrow the list.';
      data.choices.forEach(item => {
        const chosen = selected.includes(item.name);
        const choice = button('', 'option', () => {
          if (chosen) change(selected.filter(v => v!==item.name));
          else if (selected.length<4) change([...selected,item.name]);
        });
        choice.setAttribute('aria-pressed',String(chosen));
        choice.disabled = !chosen && selected.length>=4;
        const label = el('span','','label');
        const subtitle = item.example || (item.titles ? item.titles+' job title'+(item.titles===1?'':'s') :
          item.board?'Registered board':'Research lead');
        label.append(el('strong',item.name), el('small',subtitle));
        choice.append(mark(item.name),label,el('span',chosen?'✓':'+','symbol'));
        suggestions.append(choice);
      });
    } catch {
      if (controller.signal.aborted) return;
      info.textContent = 'Unable to search employers. ';
      info.append(button('Retry','link',findEmployers));
    }
  }
  let watchRequest, settings;
  async function addBoard(item) {
    watchRequest?.abort();
    const ctrl = watchRequest = new AbortController();
    settings = null;
    byId('watch-title').textContent = 'Monitor '+item.name;
    note.textContent = 'Checking your coverage…';
    const options = byId('board-options');
    options.replaceChildren();
    save.disabled = true;
    dialog.showModal();
    try {
      const current = await get(settingsPath, {signal:ctrl.signal});
      if (ctrl.signal.aborted) return;
      settings = current;
      const registered = item.boards.filter(id => Object.hasOwn(current.registry,id));
      const additions = registered.filter(id => !Object.hasOwn(current.boards,id));
      note.textContent = additions.length ? 'Choose a board to add at a 15-minute interval. This preserves your current alerts and applies after you restart the monitor.' :
        registered.length ? 'Already in your saved coverage. Start or restart your monitor for changes to take effect.' :
          'Board unavailable. Review coverage in Live monitor.';
      for(const id of registered) {
        const line = el('label'), field = el('input');
        field.type = 'checkbox';
        field.value = id;
        const minutes = current.boards[id];
        field.checked = field.disabled = Boolean(minutes);
        field.onchange = () => save.disabled = !options.querySelector('input:checked:enabled');
        line.append(field,el('span',id+' · '+(minutes || 15)+' min'+(minutes?' · Saved':'')));
        options.append(line);
      }
      options.append(link('Open Live monitor','/monitor'));
    } catch {
      if (!ctrl.signal.aborted) note.textContent = 'Unable to read coverage. Check monitor settings and try again.';
    }
  }
  byId('cancel').onclick = () => dialog.close();
  dialog.onclose = () => watchRequest?.abort();
  save.onclick = async () => {
    if (!settings || save.disabled) return;
    const {boards:existing, revision, scope, delivery, prepare, change_alerts} = settings;
    const boards = {...existing};
    const request = watchRequest;
    const fields = byId('board-options').querySelectorAll('input:checked:enabled');
    if (!fields.length) return;
    fields.forEach(field => {boards[field.value] = 15;});
    byId('board-options').querySelectorAll('input').forEach(field => field.disabled = true);
    save.disabled = true;
    note.textContent = 'Saving coverage…';
    try {
      await get(settingsPath, {method:'POST', headers:{'Content-Type':'application/json','X-RoleTrail':'local'},
        body: JSON.stringify({boards,revision,scope,delivery,prepare,change_alerts})});
      if (!request.signal.aborted) {
        dialog.close();
        notice.textContent = 'Coverage saved. Restart the monitor to begin checking the new board. ';
        notice.append(link('Open Live monitor','/monitor'));
      }
    } catch(error) {
      if (!request.signal.aborted) note.textContent = error.message==='409' ?
        'Coverage changed elsewhere. Close this dialog and reload coverage.' :
        'Could not confirm the change. Review your saved coverage before trying again.';
    }
  };
  function matrix(data) {
    const table = el('table');
    table.setAttribute('aria-label','Employer comparison');
    table.style.setProperty('--companies',data.items.length);
    const headings = table.createTHead().insertRow();
    const first = el('th');
    first.append(selected.length<4 ? button('+ Add employer','link',() => {
      search.focus();findEmployers();
    }) : el('span','Four employers'));
    headings.append(first);
    for (const item of data.items) {
      const th = el('th'), title = el('div','','identity');
      th.scope = 'col';
      const btn = button('×','remove',() => change(selected.filter(name => name!==item.name)));
      btn.setAttribute('aria-label','Remove '+item.name);
      title.append(mark(item.name),el('strong',item.name),btn);
      th.append(title);
      headings.append(th);
    }
    const body = table.createTBody();
    const line = (label,render) => {
      const tr = body.insertRow(), th = el('th',label);
      th.scope = 'row';
      tr.append(th);
      for (const item of data.items) {
        const cell = tr.insertCell();
        render(cell,item);
      }
    };
    line('Profile matches',(cell,c) => {
      const {captured,matches} = c.counts;
      const meter = el('div','','meter'), fill = el('i');
      fill.style.width = (captured ? 100*matches/captured : 0)+'%';
      meter.setAttribute('aria-hidden','true');
      meter.append(fill);
      cell.append(el('span',matches,'metric'),meter,
        el('small',captured ? 'of '+captured+' employer posting'+(captured===1?'':'s'):'No employer postings captured'));
    });
    const matchCount = n => n+(n===1?' match':' matches');
    line('India or worldwide',(cell,c) => cell.append(el('strong',matchCount(c.counts.india))));
    line('New in 7 days',(cell,c) => cell.append(el('span',matchCount(c.counts.recent))));
    if (!data.hosted) {
      line('Board confirmation',(cell,c) => {
        const count=c.counts.confirmed;
        cell.append(el('span',count===null?'Unknown':count+' still listed',count===null?'':'ok'));
        if(c.failed) cell.append(el('small','Latest check failed','warn'));
        cell.append(el('small',c.last_ok?'Last success · '+date(c.last_ok*1000,true):'No successful monitor check'));
      });
    }
    line('Pay evidence',(cell,c) => {
      if (c.pay) cell.append(link(c.pay.pay,c.pay.url,'link',true), el('small',c.pay.title));
      else cell.append(el('small','No pay listed for matches'));
    });
    line('Company evidence',(cell,c) => {
      if (!c.proof.length) cell.append(el('small','No verified label'));
      c.proof.forEach(proof => {const tag=el('div');tag.append(link(proof.label,proof.url,'link',true));cell.append(tag);});
    });
    line('Funding news',(cell,c) => {
      if (!c.funding.length) cell.append(el('small','No linked articles'));
      c.funding.forEach(news => {
        const item=el('div','','job');
        item.append(link(news.title,news.url,'link',true),el('small',date(news.date)));
        cell.append(item);
      });
    });
    line('Referral contacts',(cell,c) => cell.append(c.contacts ?
      link(c.contacts+' saved contact'+(c.contacts===1?'':'s'),'/relationships') :
      link('Find a contact','/outreach')));
    line('Captured jobs',(cell,c) => {
      c.roles.forEach(role => {
        const job=el('div','','job');
        job.append(link(role.title,'/jobs?view=all&job='+encodeURIComponent(role.id),''),
          el('small',(role.location || 'Unknown location')+' · '+date(role.seen)),
          link('Employer site ↗',role.url,'link',true));
        cell.append(job);
      });
      if(!c.roles.length) cell.append(el('small','No current records'));
      cell.append(link('Search all jobs','/jobs?view=all&q='+encodeURIComponent(c.name),'link more'));
    });
    if (!data.hosted) line('Monitoring',(cell,c) => cell.append(c.boards.length ?
      button('Review coverage','control',() => addBoard(c)) : el('small','No registered board')));
    result.replaceChildren(table);
  }
  async function update() {
    clearTimeout(timer);
    lookupRequest?.abort();
    comparisonRequest?.abort();
    const controller = comparisonRequest = new AbortController();
    byId('count').textContent = selected.length+' / 4';
    byId('clear').hidden = !selected.length;
    result.hidden = true;
    notice.textContent = '';
    if (!selected.length) {findEmployers();return;}
    hideChoices();
    notice.textContent = 'Reading your workspace…';
    try {
      const data = await get('/api/compare?'+writeParams(), {signal:controller.signal});
      if (controller.signal.aborted) return;
      selected = data.items.map(c => c.name);
      byId('count').textContent = selected.length+' / 4';
      matrix(data);
      result.hidden = false;
      result.scrollLeft = result.scrollWidth;
      notice.textContent = result.scrollWidth>result.clientWidth?'Scroll horizontally to compare all employers.':'';
    } catch {
      if (controller.signal.aborted) return;
      notice.textContent = 'Unable to load the comparison. Check your profile and retry.';
      notice.append(button('Retry','link',update));
    }
  }
  search.oninput = () => {
    clearTimeout(timer);lookupRequest?.abort();
    timer=setTimeout(findEmployers,180);
  };
  search.onclick = () => {if(choices.hidden)findEmployers();};
  search.onkeydown = event => {
    if (event.key==='Escape') {clearTimeout(timer);hideChoices();}
    if (event.key==='ArrowDown'||event.key==='Enter') {
      event.preventDefault();
      if (choices.hidden) findEmployers();
      else suggestions.querySelector('button:enabled')?.focus();
    }
  };
  byId('clear').onclick = () => change([]);
  byId('hide').onclick = hideChoices;
  window.addEventListener('popstate', () => {selected=readNames();update();});
  update();
})();
