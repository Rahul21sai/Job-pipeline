(() => {
  'use strict';
  const one = selector => document.querySelector('#finder ' + selector);
  const input = one('#query'), list = one('#results'), heading = one('#heading');
  const fmt = n => Number(n || 0).toLocaleString();
  const hints = {
    all:'Search results include saved jobs, potential openings, public pages and your original lists.',
    jobs:'Saved listings can change. Confirm availability on the linked posting before you apply.',
    leads:'These links appeared on public pages. Check the posting, employer and location before treating a link as a vacancy.',
    pages:'Matches in public website text. A keyword match alone does not establish a current opening.',
    companies:'Search the original employer names, aliases and domains. Some companies share a hiring page.',
    boards:'Verified employer endpoints. Each board has its own result in Source health.',
    register:'Job sites, startup directories, repositories and other research links from your source register.',
    portals:'Live search feeds and manual portals. Access requirements vary by publisher.',
    historical:'Earlier posting snapshots are provided for reference. Check the original listing for availability.',
    funding:'These funding reports can help identify companies to follow. They do not indicate open roles.',
    checks:'These earlier checks are historical. Open Source health for the latest scan.',
    materials:'Descriptions of your source files, notes and research. Private originals stay outside the index.',
    workflows:'Search the original workflow notes and their current implementation status.'
  };
  let query = '', kind = 'all', offset = 0, limit = 30, request;
  const node = (tag, text, className) => {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (className) el.className = className;
    return el;
  };
  function url(scope, start = 0) {
    const args = new URLSearchParams();
    if (query) args.set('q',query);
    if (scope !== 'all') args.set('kind',scope);
    if (start) args.set('offset',start);
    return '/search' + (args.size ? '?' + args : '');
  }
  function link(text, href) {
    const a = node('a',text);
    if (href.startsWith('/') && !href.startsWith('//') && !href.includes('\\')) {
      a.href = href;
    } else if (href.startsWith('https://')) {
      a.href = href; a.target = '_blank'; a.rel = 'noopener noreferrer';
    }
    return a;
  }
  function highlight(el, text) {
    const parts = query.split(/\s+/).filter(word => word.length >= 2).slice(0,8);
    if (!parts.length) { el.textContent = text; return; }
    const tokens = parts.map(word => word.replace(/[.*+?^\x24{}()|[\]\\]/g,'\\$&'));
    const pattern = new RegExp('(' + tokens.join('|') + ')','gi');
    text.split(pattern).forEach((part,i) => el.append(i % 2 ? node('mark',part) : part));
  }
  function result(row) {
    const li = node('li'), body = node('div'), actions = node('div', '', 'actions');
    body.append(node('div',row.category,'meta'));
    const target = row.kind === 'leads' ? row.url : row.href || row.url;
    const title = node('h3'), name = target ? link('',target) : title;
    highlight(name,row.name);
    if (name !== title) title.append(name);
    body.append(title);
    if (row.note) {
      const note = node('p');
      highlight(note,row.note);
      body.append(note);
    }
    if (row.reference) body.append(node('small',row.reference));
    if (row.url) {
      const label = row.kind === 'jobs' || row.kind === 'leads' ? 'View posting ↗' : 'Open site ↗';
      actions.append(link(label,row.url));
    }
    if (row.href) actions.append(link(row.action || 'View details',row.href));
    (row.links || []).filter(other => other && other !== row.url).forEach((other,i) =>
      actions.append(link(row.kind === 'leads' ? 'Source page ↗' : row.kind === 'jobs' ?
        'Publisher ↗' : 'Alternate ' + (i+1) + ' ↗', other)));
    li.append(body,actions);
    return li;
  }
  function show(data) {
    const facets = one('#facets');
    offset = data.offset; limit = data.limit;
    heading.textContent = data.groups[kind];
    one('#hint').textContent = hints[kind] || hints.all;
    facets.replaceChildren();
    for (const [id,label] of Object.entries(data.groups)) {
      if (id === 'boards') facets.append(node('small','Sources'));
      if (id === 'historical') facets.append(node('small','Reference'));
      const a = link(label,url(id));
      a.append(node('span',fmt(data.categories[id])));
      if (id === kind) a.setAttribute('aria-current','page');
      a.onclick = event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault(); kind = id; change(0);
      };
      facets.append(a);
    }
    list.replaceChildren(...data.items.map(result));
    one('.empty').hidden = data.count > 0;
    one('.pager').hidden = data.count <= limit;
    one('#total').textContent = data.count ? fmt(offset+1) + '–' + fmt(offset+data.items.length)
      + ' of ' + fmt(data.count) : 'No matches';
    one('#page').textContent = 'Page ' + fmt(Math.floor(offset/limit)+1) + ' of ' + fmt(Math.ceil(data.count/limit));
    one('#previous').disabled = offset === 0;
    one('#next').disabled = offset+limit >= data.count;
  }
  async function load() {
    request?.abort();
    const controller = request = new AbortController();
    list.setAttribute('aria-busy','true');
    one('#total').textContent = 'Searching…';
    one('#warning').hidden = one('.empty').hidden = one('.pager').hidden = true;
    const args = new URLSearchParams({q:query,kind,offset});
    try {
      const reply = await fetch('/api/search?' + args,{cache:'no-store',signal:controller.signal});
      if (!reply.ok) throw Error();
      const data = await reply.json();
      if (!controller.signal.aborted) show(data);
    } catch (err) {
      if (controller.signal.aborted) return;
      one('#warning').hidden = false;
      one('#total').textContent = '';
      list.replaceChildren();
    } finally {
      if (!controller.signal.aborted) list.setAttribute('aria-busy','false');
    }
  }
  function change(start, top = false) {
    offset = Math.max(0,start);
    history.pushState(null,'',url(kind,offset));
    if (top) heading.scrollIntoView({block:'start'});
    load();
  }
  function restore() {
    const args = new URLSearchParams(location.search);
    input.value = query = (args.get('q') || '').trim().slice(0,200);
    kind = Object.hasOwn(hints,args.get('kind')) ? args.get('kind') : 'all';
    offset = Math.max(0,parseInt(args.get('offset'),10) || 0);
    load();
  }
  one('#lookup').onsubmit = e => { e.preventDefault(); query = input.value.trim(); change(0); };
  one('.suggestions').onclick = e => {
    if (e.target.tagName !== 'BUTTON') return;
    input.value = query = e.target.textContent;
    kind = 'all'; change(0);
  };
  one('.empty button').onclick = () => {input.value = query = ''; kind = 'all'; change(0); input.focus();};
  one('#warning button').onclick = load;
  one('#previous').onclick = () => change(offset-limit,true);
  one('#next').onclick = () => change(offset+limit,true);
  window.addEventListener('popstate',restore);
  restore();
})();
