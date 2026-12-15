(() => {
  'use strict';
  const id = name => document.getElementById(name);
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const hints = {
    portals: 'Search feeds run with discovery. For manual portals, save the posting link in the research inbox and verify it with the employer.',
    careers: 'These careers pages are part of the company list. Connected shows direct boards. Website checks can also surface unverified openings.',
    companies: 'Connected shows direct boards. Recent jobs are individual postings matched through other sources. Potential openings and indexed pages still need verification.',
    register: 'Original job sites, engineering projects and research notes. A reference here does not enable polling.',
    evidence: 'Past checks, opening snapshots and funding articles. Verify a current posting before applying.',
    workflows: 'Review each workflow’s setup, current status and recovery steps.',
    materials: 'Source descriptions and research notes. Private documents remain outside this directory.'
  };
  const input = id('search'), category = id('category'), list = id('list');
  const pages = document.querySelector('#library .pages');
  const params = new URLSearchParams(location.search);
  let group = Object.hasOwn(hints, params.get('group')) ? params.get('group') : 'portals';
  let offset = Number.parseInt(params.get('offset'), 10) || 0;
  let selected = params.get('category') || '', seq = 0, limit = 30, timer;
  input.value = (params.get('q') || '').slice(0, 200);
  const format = n => n.toLocaleString();
  function row(item) {
    const li = el('li'), label = el('div'), detail = el('div'), actions = el('div', '', 'actions');
    label.append(el('strong', item.name), el('span', item.category, 'source-type'));
    detail.append(el('p', item.note));
    if (item.reference) detail.append(el('small', item.reference));
    const links = [item.url, ...item.links].filter(Boolean);
    links.forEach((url, i) => {
      const link = el('a', i ? 'Alternate ' + i + ' ↗' : 'Open site ↗');
      link.href = url;
      link.setAttribute('aria-label', link.textContent + ' · ' + item.name);
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      actions.append(link);
    });
    if (group === 'companies' || group === 'careers') {
      const openings = el('a','Recent jobs');
      openings.href = '/openings?employer=' + encodeURIComponent(item.name);
      actions.append(openings);
    }
    if (item.href) {
      const link = el('a', item.action);
      link.href = item.href;
      actions.append(link);
    }
    li.append(label, detail, actions);
    return li;
  }
  async function refresh() {
    const current = ++seq;
    const args = new URLSearchParams({group, q:input.value.trim(), category:selected, offset});
    list.setAttribute('aria-busy','true');
    try {
      const response = await fetch('/api/resources?' + args);
      if (!response.ok) throw Error();
      const data = await response.json();
      if (current !== seq) return;
      offset = data.offset;
      limit = data.limit;
      const end = offset + data.items.length;
      id('groups').replaceChildren(...Object.entries(data.groups).map(([key,name]) => {
        const link = el('a', name);
        link.href = '/resources?group=' + encodeURIComponent(key);
        if (group === key) link.setAttribute('aria-current','page');
        return link;
      }));
      category.replaceChildren(new Option('All categories (' + format(data.total) + ')', ''),
        ...Object.entries(data.categories).map(([key,n]) => new Option(key + ' (' + format(n) + ')', key)));
      category.value = selected;
      id('hint').textContent = hints[group];
      id('count').textContent = data.count ? format(offset + 1) + '–' + format(end) + ' of ' + format(data.count) : '0 results';
      list.replaceChildren(...data.items.map(row));
      id('empty').hidden = data.count > 0;
      id('empty').textContent = 'No matching resources. Clear the filters or try another group.';
      pages.hidden = data.count <= limit;
      id('prev').disabled = offset === 0;
      id('next').disabled = end >= data.count;
      id('page').textContent = 'Page ' + (1 + offset / limit) + ' of ' + Math.ceil(data.count / limit);
      args.set('offset', offset);
      for (const key of ['offset','q','category']) if (!args.get(key) || (key === 'offset' && !offset)) args.delete(key);
      history.replaceState(null,'','?' + args);
    } catch {
      if (current !== seq) return;
      id('count').textContent = '';
      id('empty').textContent = 'Could not read the resource directory. Reload to try again.';
      id('empty').hidden = false;
      list.replaceChildren();
      pages.hidden = true;
    } finally {
      if (current === seq) list.removeAttribute('aria-busy');
    }
  }
  input.oninput = () => {
    ++seq;
    clearTimeout(timer);
    offset = 0;
    timer = setTimeout(refresh,180);
  };
  category.onchange = () => { selected = category.value; offset = 0; refresh(); };
  id('clear').onclick = () => { selected = input.value = ''; offset = 0; refresh(); input.focus(); };
  for (const [button,dir] of [['prev',-1],['next',1]]) {
    id(button).onclick = async () => {
      offset += dir * limit;
      await refresh();
      input.focus({preventScroll:true});
      input.scrollIntoView({block:'center'});
    };
  }
  refresh();
})();
