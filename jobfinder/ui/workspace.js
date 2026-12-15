// Derived from the displayed employer name. No external logo requests.
window.RoleTrail = Object.freeze({
  employerMark(company) {
    const words = String(company || '').match(/[\p{L}\p{N}]+/gu) || [];
    const initials = words.length > 1 ? Array.from(words[0])[0] + Array.from(words[1])[0]
      : Array.from(words[0] || '•').slice(0, 2).join('');
    const tone = Array.from(company || '').reduce((sum, char) => sum + char.codePointAt(0), 0) % 4;
    const mark = document.createElement('span');
    mark.className = 'employer-mark tone-' + tone;
    mark.setAttribute('aria-hidden','true');
    mark.textContent = initials.toLocaleUpperCase();
    return mark.outerHTML;
  }
});

// The palette is a shortcut to actual links. It never executes a mutation.
(() => {
  const find = selector => document.querySelector(selector);
  const modal = find('#rt-palette');
  const input = find('#rt-query');
  const results = find('#rt-results');
  const menu = find('#rt-open');
  const launcher = find('#rt-search');
  const label = modal.querySelector('[role="status"]');
  const links = [...document.querySelectorAll('#site-nav a,.rt-private')];
  const buttons = [...document.querySelectorAll('.rt-themes [data-mode]')];
  if (navigator.platform.includes('Mac')) {
    launcher.querySelector('kbd').textContent = '⌘ K';
  }
  let selected, entries, restore, timer, pending;
  const reset = () => {
    clearTimeout(timer);
    pending?.abort();
  };
  function highlight(index) {
    selected = index;
    for (const [i, node] of Array.from(results.children).entries()) {
      node.setAttribute('aria-selected', String(i === index));
    }
    const current = results.children[index];
    if (!current) return input.removeAttribute('aria-activedescendant');
    input.setAttribute('aria-activedescendant', current.id);
    current.scrollIntoView({block:'nearest'});
  }
  function draw(items, message) {
    entries = items;
    const children = items.map((item, index) => {
      const option = document.createElement('div');
      option.id = 'rt-option-' + index;
      option.setAttribute('role', 'option');
      const text = document.createElement('span');
      text.textContent = item.title;
      const detail = document.createElement('small');
      detail.textContent = item.info;
      option.append(text, detail);
      option.addEventListener('click', () => openItem(item));
      return option;
    });
    results.replaceChildren(...children);
    label.textContent = message || (items.length ? items.length + ' results' : 'No matching records or pages');
    highlight(0);
  }
  function openItem(item) {
    if (!item) return;
    modal.close();
    if (item.button) item.button.click();
    else location.assign(item.url);
  }
  async function query() {
    reset();
    const value = input.value.trim();
    const contains = text => text.toLowerCase().includes(value.toLowerCase());
    const pages = links.filter(a => contains(a.textContent)).map(a => ({
      title:a.textContent.trim(), info:'Go to', url:a.href
    }));
    const modes = buttons.map(button => ({title:button.textContent + ' theme', info:'Appearance', button}));
    pages.push(...modes.filter(mode => contains(mode.title)));
    if (!value) return draw(pages, 'Pages and appearance');
    const allSources = find('#site-nav a[href="/search"]');
    if (allSources) pages.unshift({title:'Search everything for “' + value + '”',
      info:'Jobs, leads and resources', url:'/search?q=' + encodeURIComponent(value)});
    draw(pages, 'Searching workspace…');
    const controller = new AbortController();
    pending = controller;
    timer = setTimeout(async () => {
      const params = new URLSearchParams({view:'all', q:value});
      const read = async url => {
        const reply = await fetch(url, {signal:controller.signal, cache:'no-store'});
        if (!reply.ok) throw Error('Search unavailable');
        return reply.json();
      };
      const [catalog, records] = await Promise.allSettled([
          allSources ? read('/api/search?q=' + encodeURIComponent(value) + '&kind=jobs')
            : read('/api/catalog/jobs?' + params + '&limit=5&sort=relevance'),
        value.length > 1 ? read('/api/workspace/search?q=' + encodeURIComponent(value)) : {records:[]}
      ]);
      if (controller.signal.aborted) return;
      const {jobs = [], total = 0} = catalog.value || {};
        const hits = allSources ? (catalog.value?.items || []).slice(0,5).map(row => ({
          title:row.name, info:row.category, url:row.href
        })) : jobs.map(job => ({
        title:job.title, info:job.company, url:'/jobs?' + params + '&job=' + encodeURIComponent(job.id)
      }));
        if (!allSources && total > hits.length) hits.push({title:'View all matching jobs',info:String(total),url:'/jobs?' + params});
      const partial = catalog.status === 'rejected' || records.status === 'rejected';
        const results = allSources && hits.length && pages.length === 1 ? [...hits,...pages] : [...pages,...hits];
        draw([...results,...(records.value?.records || [])],
        partial ? 'Some results unavailable. Edit the query to retry.' : '');
      }, allSources ? 450 : 180);
  }
  function show() {
    if (modal.open) return input.select();
    if (find('dialog[open]')) return;
    restore = document.activeElement;
    menu.checked = false;
    input.value = '';
    modal.showModal();
    query();
    input.focus();
  }
  launcher.addEventListener('click', show);
  input.addEventListener('input', query);
  modal.querySelector('button').addEventListener('click', () => modal.close());
  modal.addEventListener('close', () => {
    if (modal.open) return; // An immediate reopen already owns a new query.
    reset();
    restore?.focus({preventScroll:true});
  });
  modal.addEventListener('click', event => {
    if (event.target === modal) modal.close();
  });
  document.addEventListener('keydown', event => {
    if (event.isComposing) return;
    const key = event.key;
    const quick = (event.ctrlKey || event.metaKey) && key.toLowerCase() === 'k';
    const slash = key === '/' && !event.target.closest('input,textarea,select,[contenteditable]');
    if (quick || (slash && !modal.open)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      show();
    } else if (modal.open) {
      event.stopImmediatePropagation();
      if (key === 'Escape') {
        event.preventDefault();
        modal.close();
      } else if (key === 'Enter' && event.target === input) {
        event.preventDefault();
        openItem(entries[selected]);
      } else if (['ArrowDown','ArrowUp'].includes(key) && entries.length) {
        event.preventDefault();
        highlight((selected + (key === 'ArrowDown' ? 1 : -1) + entries.length) % entries.length);
      }
    } else if (key === 'Escape' && menu.checked) {
      menu.checked = false;
      menu.focus();
    }
  }, true);

  const current = find('#site-nav [aria-current]');
  if (current && innerWidth > 850) current.scrollIntoView({block:'nearest'});
})();
