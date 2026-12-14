(() => {
  'use strict';
  const byId = (id) => document.getElementById(id);
  const api = '/api/connector-setup';
  const groups = [
    ['Collect leads', ['gmail', 'telegram', 'x', 'instagram']],
    ['Alerts and tracking', ['telegram_alerts', 'whatsapp', 'email', 'notion']],
  ];
  const details = {
    gmail: [
      'Collect job links from a Gmail label you select in Sources.',
      'Enable the Gmail API in your Google Cloud project. Create an OAuth client for a Desktop app, then enter its client ID and secret.',
    ],
    telegram: [
      'Read links you forward to a dedicated intake bot.',
      'Create a dedicated bot with BotFather. Open a private chat with that bot and use your own numeric Telegram user ID for intake.',
    ],
    x: [
      'Find public posts for a search you run in Sources.',
      'In the X developer portal, open an app with access to recent search and obtain its bearer token.',
    ],
    instagram: [
      'Discover public posts for a hashtag you select in Sources.',
      'Use a professional Instagram account and an authorized Meta app with hashtag search access. Enter the account ID and its access token.',
    ],
    telegram_alerts: [
      'Deliver personal job alerts to your Telegram chat.',
      'Create a Telegram bot through BotFather, start a chat with it and use the chat ID for your own alerts.',
    ],
    whatsapp: [
      'Deliver the personal shortlist digest to your WhatsApp number.',
      'In WhatsApp Manager, locate the business phone number ID, API token and approved digest template. Include the country code in your destination number.',
    ],
    email: [
      'Deliver personal email digests through your mail account.',
      'Choose a supported mail provider and enter its SMTP credentials and destination. Your provider must allow SMTP authentication.',
    ],
    notion: [
      'Sync application records with your selected Notion tracker.',
      'Create a Notion integration, grant it access to your tracker and enter its token and data source ID.',
    ],
  };
  const providers = new Map();
  const form = byId('credentials-form');
  let activeId = '';
  let pending = false;

  function showMessage(text, isError = false) {
    const result = byId('action-result');
    result.textContent = text;
    result.hidden = !text;
    result.dataset.error = String(isError);
  }

  function addField(field) {
    const container = document.createElement('div');
    const label = document.createElement('label');
    const input = document.createElement(field.options?.length ? 'select' : 'input');
    input.id = 'account-field-' + field.name;
    input.name = field.name;
    input.required = !field.optional;
    label.htmlFor = input.id;
    label.textContent = field.label + (field.optional ? ' (optional)' : '');
    if (field.options?.length) {
      for (const value of field.options) input.add(new Option(value, value));
    } else {
      input.type = field.secret ? 'password' : 'text';
      input.autocomplete = field.secret ? 'new-password' : 'off';
      input.spellcheck = false;
    }
    container.append(label, input);
    byId('fields').append(container);
  }

  function edit(open) {
    const item = providers.get(activeId);
    form.reset();
    byId('fields').replaceChildren();
    const needsLoopback = item.oauth && location.hostname === 'localhost' && location.protocol === 'http:';
    byId('google-local').hidden = !needsLoopback;
    if (needsLoopback) {
      const target = new URL('/settings/connections#gmail', location.href);
      target.hostname = '127.0.0.1';
      byId('google-local-link').href = target.href;
    }
    if (open && !needsLoopback) item.fields.forEach(addField);
    byId('save').hidden = needsLoopback;
    byId('consent-note').hidden = needsLoopback;
    form.hidden = !open;
    byId('edit').hidden = open;
    byId('cancel').hidden = !item.configured;
  }

  function display(id, focus = false) {
    const item = providers.get(id);
    if (!item) return;
    activeId = id;
    for (const link of byId('provider-list').querySelectorAll('a')) {
      if (link.hash === '#' + id) link.setAttribute('aria-current', 'true');
      else link.removeAttribute('aria-current');
    }
    const state = item.verification;
    const disabled = state === 'disabled';
    byId('provider-title').textContent = item.label;
    byId('provider-state').dataset.state = state;
    byId('provider-state').textContent = disabled ? 'Planned for V2' : !item.configured ? 'Needs setup'
      : state === 'verified' ? 'Access verified' : state === 'failed' ? 'Check failed' : 'Ready to check';
    byId('purpose').textContent = disabled ? item.check_description : details[id][0];
    byId('setup-guide').textContent = details[id][1];
    byId('account-location').textContent = item.managed ? 'Saved on this computer'
      : item.configured ? 'Supplied in your local environment' : 'None configured';
    const when = item.checked_at ? new Date(item.checked_at) : null;
    const checked = when && Number.isFinite(when.getTime());
    byId('last-check').textContent = disabled ? 'Disabled' : state === 'untested' ? 'Never checked'
      : (state === 'verified' ? 'Passed' : 'Failed') + (checked ? ' · ' + when.toLocaleString() : '');
    byId('check-description').textContent = item.check_description;
    byId('check-section').hidden = !item.configured;
    byId('verify').hidden = item.verify_supported === false;
    const intake = groups[0][1].includes(id);
    byId('use-connection').href = '/connections#' + (intake ? id : 'delivery');
    byId('use-connection').textContent = intake ? 'Open source preview' : 'Open alerts and sync';
    byId('consent-note').textContent = item.oauth
      ? 'Google will ask for read-only access to your mailbox. In Sources, you choose the label RoleTrail reads for each preview.'
      : 'Saving stores these settings on this computer. Use the separate access check to contact the provider.';
    byId('save').textContent = item.oauth ? 'Continue to Google' : 'Save on this computer';
    byId('edit').textContent = item.oauth ? 'Reconnect account' : 'Replace settings';
    byId('remove-section').hidden = !item.managed;
    byId('forget').hidden = false;
    byId('confirm-remove').hidden = true;
    form.closest('.credentials').hidden = disabled;
    edit(!disabled && !item.configured);
    setBusy(pending);
    showMessage('');
    if (focus) byId('provider-title').focus({preventScroll: window.innerWidth > 690});
  }

  function setBusy(value) {
    pending = value;
    for (const control of byId('provider').querySelectorAll('button,input,select')) control.disabled = value;
    byId('provider').setAttribute('aria-busy', String(value));
  }

  function selectedId() {
    const id = location.hash.slice(1);
    return providers.has(id) ? id : byId('provider-list').querySelector('a')?.hash.slice(1);
  }

  function updateDirectory(items) {
    providers.clear();
    for (const item of items) if (Object.hasOwn(details, item.id)) providers.set(item.id, item);
    const list = byId('provider-list');
    list.replaceChildren();
    for (const [heading, ids] of groups) {
      if (!ids.some(id => providers.has(id))) continue;
      const title = document.createElement('h3');
      title.textContent = heading;
      list.append(title);
      for (const id of ids) {
        if (!providers.has(id)) continue;
        const link = document.createElement('a');
        link.href = '#' + id;
        link.textContent = providers.get(id).label;
        list.append(link);
      }
    }
  }

  async function readSettings() {
    const response = await fetch(api, {cache:'no-store', credentials:'same-origin'});
    if (!response.ok) throw new Error('local settings unavailable');
    const {connectors} = await response.json();
    updateDirectory(connectors);
  }

  async function load() {
    const status = byId('setup-status');
    status.textContent = 'Reading local settings…';
    status.hidden = false;
    byId('retry').hidden = true;
    byId('setup-layout').hidden = true;
    try {
      await readSettings();
      if (!providers.size) {
        status.textContent = 'No account connections are available in this installation.';
        return;
      }
      status.hidden = true;
      byId('setup-layout').hidden = false;
      display(selectedId());
    } catch {
      status.textContent = 'Local settings could not be read. Open RoleTrail on this computer using its localhost address and retry.';
      byId('retry').hidden = false;
    }
  }

  const failures = {
    save: 'Settings could not be saved. Check the required fields and try again.',
    verify: 'The access check did not succeed. Check the account permissions and connection before trying again.',
    clear: 'RoleTrail could not confirm removal. Check the local settings before trying again.',
    authorize: 'Google authorization could not start. Check your Desktop app credentials and local address.',
  };

  async function perform(action, payload = {}) {
    if (pending) return;
    const id = activeId;
    if (providers.get(id)?.verification === 'disabled' && action !== 'clear') return;
    setBusy(true);
    showMessage(action === 'verify' ? 'Checking access with the provider…' : 'Updating local settings…');
    try {
      const response = await fetch(api + '/' + id + '/' + action, {
        method:'POST', cache:'no-store', credentials:'same-origin',
        headers:{'Content-Type':'application/json', 'X-RoleTrail':'local'}, body:JSON.stringify(payload),
      });
      if (!response.ok && (action === 'save' || action === 'authorize') && [400, 422].includes(response.status)) {
        // Only show known field labels. Provider or network error bodies can contain submitted values.
        const problem = await response.json().catch(() => ({}));
        const bad = providers.get(id).fields.find(field => problem.detail === 'Check the field “' + field.label + '”.');
        if (activeId === id) {
          const hint = problem.detail === 'Choose separate Telegram bots for intake and alerts.'
            ? 'Use a different bot for Telegram intake and alerts.' : failures[action];
          showMessage(bad ? 'Check the ' + bad.label + ' field and try again.' : hint, true);
          if (bad) {
            setBusy(false);
            byId('account-field-' + bad.name)?.focus();
          }
        }
        return;
      }
      if (!response.ok) throw new Error('request failed');
      const result = await response.json();
      if (action === 'authorize') {
        const target = new URL(result.authorization_url);
        if (target.origin !== 'https://accounts.google.com' || target.username || target.password ||
            target.pathname !== '/o/oauth2/v2/auth') throw new Error('unexpected OAuth destination');
        form.reset();
        location.assign(target.href);
        return;
      }
      if (result.id !== id) throw new Error('unexpected connector');
      providers.set(id, result);
      if (activeId !== id) return;
      display(id);
      const failed = action === 'verify' && result.verification !== 'verified';
      const messages = {
        save:'Settings saved on this computer. Run a read-only check when you are ready.',
        clear:'RoleTrail removed its saved settings for this account.',
        verify:failed ? failures.verify : 'Access check passed.',
      };
      showMessage(messages[action], failed);
      byId('action-result').focus({preventScroll:true});
    } catch {
      if (activeId !== id) return;
      // The provider may have finished even if its response did not reach the browser.
      try { await readSettings(); if (activeId === id) display(id); } catch { /* Offer a retry. */ }
      if (activeId === id) showMessage(failures[action], true);
    } finally {
      setBusy(false);
    }
  }

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const item = providers.get(activeId);
    const fields = Object.fromEntries(new FormData(form));
    perform(item.oauth ? 'authorize' : 'save', {fields});
  });
  byId('edit').addEventListener('click', () => {
    showMessage('');
    edit(true);
    byId('fields').querySelector('input,select')?.focus();
  });
  byId('cancel').addEventListener('click', () => { edit(false); byId('edit').focus(); });
  byId('verify').addEventListener('click', () => perform('verify'));
  byId('forget').addEventListener('click', () => {
    byId('forget').hidden = true;
    byId('confirm-remove').hidden = false;
    byId('cancel-forget').focus();
  });
  byId('cancel-forget').addEventListener('click', () => {
    byId('confirm-remove').hidden = true;
    byId('forget').hidden = false;
    byId('forget').focus();
  });
  byId('confirm-forget').addEventListener('click', () => perform('clear'));
  byId('retry').addEventListener('click', load);
  window.addEventListener('hashchange', () => display(selectedId(), true));
  window.addEventListener('pageshow', (event) => { if (event.persisted) { form.reset(); load(); } });
  load();
})();
