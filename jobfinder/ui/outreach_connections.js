(() => {
  const fileInput = el('connections-file');
  const resultList = el('connections-results');
  const controls = el('connections-controls');
  const normalize = text => text.normalize('NFKC').trim().replace(/\s+/g, ' ').toLowerCase();
  let contacts = [], version = 0;

  // Read quoted CSV records, including escaped quotes and embedded newlines.
  // Keep only the fields used by the contact picker after each row.
  function parse(text) {
    text = text.replace(/^\uFEFF/, '');
    const people = [];
    let columns = null, field = '', row = [], quoted = false, afterQuote = false;
    function finishField() {
      if (row.length >= 128 || field.length > 16384) throw Error('The CSV contains an oversized field or row.');
      row.push(field.trim());
      field = '';
      afterQuote = false;
    }
    function finishRow() {
      finishField();
      if (!columns) {
        const names = row.map(normalize);
        if (['first name', 'last name', 'company'].every(name => names.includes(name))) {
          columns = Object.fromEntries(['first name','last name','company','position','url'].map(name => [name, names.indexOf(name)]));
        }
      } else {
        const first = row[columns['first name']] || '', last = row[columns['last name']] || '';
        if (first || last) {
          if (people.length >= 30000) throw Error('Choose a CSV with up to 30,000 contacts.');
          const name = [first, last].filter(Boolean).join(' ');
          const company = row[columns.company] || '', position = row[columns.position] || '';
          const profile = profileLink(row[columns.url] || '');
          people.push({first, name, company, position, profile, employer: normalize(company),
            title: normalize(position), search: normalize([name, company, position].join(' '))});
        }
      }
      row = [];
    }
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (quoted) {
        if (ch !== '"') field += ch;
        else if (text[i + 1] === '"') { field += '"'; i++; }
        else { quoted = false; afterQuote = true; }
      } else if (ch === ',') finishField();
      else if (ch === '\r' || ch === '\n') {
        finishRow();
        if (ch === '\r' && text[i + 1] === '\n') i++;
      } else if (afterQuote) {
        if (!/\s/.test(ch)) throw Error('The CSV contains an invalid quoted field.');
      } else if (ch === '"' && !field) quoted = true;
      else field += ch;
    }
    if (quoted) throw Error('The CSV contains an unfinished quoted field.');
    if (field.length || row.length || afterQuote) finishRow();
    if (!columns) throw Error('Choose a LinkedIn CSV with First Name, Last Name and Company headers.');
    return people;
  }

  function render() {
    resultList.replaceChildren();
    if (controls.hidden) return;
    const company = normalize(value('company'));
    const terms = normalize(value('connections-query')).split(' ').filter(Boolean);
    const roleTerms = normalize(value('contact-role')).split(' ').filter(Boolean);
    if (!company && !terms.length) {
      status('connections-status', 'Enter a company or search your imported connections.');
      return;
    }
    const ranked = [];
    for (const person of contacts) {
      const sameCompany = company && person.employer === company;
      if (terms.length ? !terms.every(term => person.search.includes(term)) : !sameCompany) continue;
      const titleScore = roleTerms.filter(term => person.title.includes(term)).length;
      ranked.push({person, score: (sameCompany ? roleTerms.length + 1 : 0) + titleScore});
    }
    ranked.sort((a, b) => b.score - a.score || a.person.name.localeCompare(b.person.name));
    for (const {person} of ranked.slice(0, 30)) {
      const item = node('li', '');
      const name = node('strong', person.name);
      const detail = node('span', [person.position, person.company].filter(Boolean).join(' · '));
      const choose = node('button', 'Use this person');
      choose.type = 'button';
      choose.setAttribute('aria-label', 'Use ' + person.name);
      choose.addEventListener('click', () => {
        el('name').value = person.first || person.name;
        el('linkedin-profile').value = person.profile;
        el('name').dispatchEvent(new Event('input', {bubbles: true}));
        status('connections-status', person.name + ' selected. ' +
          (person.profile ? 'Review their profile and build your note.' : 'Add their public profile URL before opening LinkedIn.'));
      });
      item.append(name, document.createTextNode(' · '), detail);
      if (person.profile) {
        const profile = node('a', 'Review profile');
        profile.href = person.profile;
        profile.target = '_blank';
        profile.rel = 'noopener noreferrer';
        item.append(document.createTextNode(' '), profile);
      }
      item.append(document.createTextNode(' '), choose);
      resultList.append(item);
    }
    const suffix = terms.length ? ' in your export.' : ' at ' + value('company') + '.';
    const matches = ranked.length === 1 ? '1 match' : ranked.length + ' matches';
    status('connections-status', matches + suffix + (ranked.length > 30 ? ' Showing the first 30.' : ''));
  }

  function clear() {
    version++;
    contacts = [];
    fileInput.value = '';
    el('connections-query').value = '';
    controls.hidden = true;
    resultList.replaceChildren();
    status('connections-status', '');
  }

  fileInput.addEventListener('change', async () => {
    const file = fileInput.files[0];
    clear();
    if (!file) return;
    const ticket = version;
    try {
      if (file.size > 5 * 1024 * 1024) throw Error('Choose a CSV no larger than 5 MiB.');
      const data = await file.text();
      if (ticket !== version) return;
      contacts = parse(data);
      controls.hidden = false;
      render();
    } catch (error) {
      if (ticket === version) status('connections-status', error.message);
    }
  });
  el('connections-clear').addEventListener('click', () => {
    clear();
    status('connections-status', 'Cleared imported connections.');
  });
  for (const id of ['connections-query', 'company', 'contact-role']) el(id).addEventListener('input', render);
})();
