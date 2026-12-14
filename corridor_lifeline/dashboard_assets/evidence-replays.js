'use strict';
/* Historical evidence from the backend. Viewing starts no model or source request. */
(() => {
  const $ = id => document.getElementById(id);
  const state = {cases: [], selected: 0, step: 0};
  const titles = ['What happened', 'What AtlasIQ found', 'Assumed financial value'];
  const nextLabels = ['Next: AtlasIQ’s test', 'Next: Assumed value', 'Next case'];
  const element = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const text = value => typeof value === 'string' && value.trim() ? value : 'Not established';
  const dollars = value => typeof value === 'number' && Number.isFinite(value)
    ? (value < 0 ? '−' : '') + 'US$' + Math.abs(value).toLocaleString('en-US', {maximumFractionDigits: 0})
    : 'Not established';
  const safeUrl = (value, local) => {
    if (typeof value !== 'string') return null;
    try {
      const url = new URL(value, location.origin);
      if (local && url.origin === location.origin && url.pathname === '/sissingue-replay') return url.pathname;
      if (!local && url.protocol === 'https:' && !url.username && !url.password) return url.href;
    } catch {}
    return null;
  };
  function metrics(rows, assumed = false) {
    const list = element('dl', undefined, 'replay-metrics' + (assumed ? ' assumed' : ''));
    for (const row of rows) {
      const item = element('div', undefined, 'replay-metric');
      item.append(element('dt', text(row.label)), element('dd', text(row.value)));
      list.append(item);
    }
    return list;
  }
  function details(title, lines) {
    const disclosure = element('details');
    disclosure.append(element('summary', title));
    const list = element('ul');
    for (const line of lines || []) list.append(element('li', text(line)));
    disclosure.append(list);
    return disclosure;
  }
  function address() {
    const selected = state.cases[state.selected];
    const url = new URL(location.href);
    url.searchParams.set('case', selected.id);
    url.searchParams.set('step', String(state.step + 1));
    history.replaceState(null, '', url.pathname + url.search);
  }
  function render(focus = false) {
    const item = state.cases[state.selected];
    if (!item) return;
    $('replay-case-title').textContent = text(item.title);
    $('replay-case-subtitle').textContent = text(item.subtitle);
    for (const button of $('replay-cases').querySelectorAll('button')) button.setAttribute('aria-pressed', String(button.dataset.case === item.id));
    for (const button of document.querySelectorAll('[data-step]')) {
      if (Number(button.dataset.step) === state.step) button.setAttribute('aria-current', 'step');
      else button.removeAttribute('aria-current');
    }
    const content = $('replay-content');
    content.replaceChildren();
    const type = ['Documented facts', 'Recorded AtlasIQ test', 'Assumed scenario · not historical savings'][state.step];
    content.append(element('span', type, 'replay-type ' + ['', 'test', 'assumed'][state.step]));
    const heading = element('h3', titles[state.step]);
    heading.id = 'replay-step-title';
    content.append(heading);
    if (state.step === 0) {
      content.append(element('p', text(item.event), 'replay-intro'), metrics(item.real_metrics || []));
      content.append(element('p', 'These figures describe what the company reported. They do not measure losses AtlasIQ could have prevented.', 'replay-note'));
    } else if (state.step === 1) {
      const test = item.test || {};
      content.append(element('p', text(test.summary), 'replay-intro'));
      const results = [{label: 'Evidence verdict', value: text(test.verdict)}, ...(test.results || [])];
      content.append(metrics(results));
      content.append(element('p', 'Missing or stale evidence stays unknown. This test does not prove an earlier warning or a prevented disruption.', 'replay-note'));
      content.append(details('What could not be established', test.limits));
    } else {
      const scenario = item.scenario || {};
      content.append(element('p', text(scenario.summary), 'replay-intro'));
      if (scenario.available === true) {
        content.append(metrics([
          {label: 'Downside assumption', value: dollars(scenario.downside_usd)},
          {label: 'Base assumption', value: dollars(scenario.base_usd)},
          {label: 'Upside assumption', value: dollars(scenario.upside_usd)}
        ], true));
        content.append(element('p', 'Modeled quarterly contribution under assumptions. Actual historical savings and permanent lifetime savings remain unknown. A positive scenario is not a measured result.', 'replay-note'));
        content.append(details('Assumptions behind these values', scenario.assumptions));
        const href = safeUrl(scenario.link, true);
        if (href) {
          const link = element('a', 'Change the assumptions →', 'replay-link-button');
          link.href = href;
          content.append(link);
        }
      } else {
        content.append(metrics([{label: 'Verified savings estimate', value: 'Not established'}]));
        content.append(element('p', 'There is no defensible financial estimate for this case. Missing customer data has not been replaced with invented costs or stock levels.', 'replay-note'));
        if (scenario.assumptions?.length) content.append(details('What would be needed to estimate value', scenario.assumptions));
      }
    }
    const sources = $('replay-source-list');
    sources.replaceChildren();
    for (const source of item.sources || []) {
      const li = element('li');
      const href = safeUrl(source.url, false);
      if (href) {
        const link = element('a', text(source.title));
        link.href = href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        li.append(link);
      } else li.append(element('span', text(source.title)));
      if (source.note || source.date) li.append(element('span', [source.date, source.note].filter(Boolean).join(' · '), 'replay-source-meta'));
      sources.append(li);
    }
    if (!sources.childNodes.length) sources.append(element('li', 'No source links were returned for this record.'));
    $('replay-back').disabled = state.step === 0;
    $('replay-next').textContent = nextLabels[state.step];
    $('replay-step-count').textContent = 'Step ' + (state.step + 1) + ' of 3';
    address();
    if (focus) content.focus({preventScroll: true});
  }
  function showError(signIn, message) {
    $('replay-message').hidden = true;
    $('replay-workspace').hidden = true;
    $('replay-error').hidden = false;
    $('replay-error-title').textContent = signIn ? 'Sign in to view the replays' : 'Research could not be loaded';
    $('replay-error-copy').textContent = signIn ? 'Open Workspace sign-in, then return here. No recorded case data has been loaded.' : message;
    $('replay-retry').hidden = signIn;
  }
  async function load() {
    $('replay-error').hidden = true;
    $('replay-workspace').hidden = true;
    $('replay-message').hidden = false;
    $('replay-message').textContent = 'Loading recorded research from AtlasIQ…';
    try {
      const response = await fetch('/api/historical-replays', {credentials: 'same-origin', headers: {'Accept': 'application/json'}, cache: 'no-store'});
      if (response.status === 401) { showError(true); return; }
      if (!response.ok) throw new Error('The recorded research service is unavailable. Try again; no example values have been substituted.');
      const payload = await response.json();
      if (!Array.isArray(payload.cases) || !payload.cases.length || payload.cases.some(item => !item || typeof item.id !== 'string' || !/^[a-z0-9-]{1,64}$/.test(item.id) || typeof item.title !== 'string')) throw new Error('The research response is incomplete. No case results have been displayed.');
      if (new Set(payload.cases.map(item => item.id)).size !== payload.cases.length) throw new Error('The research response contains conflicting case records.');
      state.cases = payload.cases;
      const params = new URLSearchParams(location.search);
      state.selected = Math.max(0, state.cases.findIndex(item => item.id === params.get('case')));
      const step = Number(params.get('step'));
      state.step = Number.isInteger(step) && step >= 1 && step <= 3 ? step - 1 : 0;
      const picker = $('replay-cases');
      picker.replaceChildren();
      for (const [index, item] of state.cases.entries()) {
        const button = element('button', text(item.title));
        button.type = 'button';
        button.dataset.case = item.id;
        button.addEventListener('click', () => {state.selected = index; state.step = 0; render();});
        picker.append(button);
      }
      $('replay-message').hidden = true;
      $('replay-workspace').hidden = false;
      render();
    } catch (error) { showError(false, error.message || 'The recorded research could not be loaded.'); }
  }
  for (const button of document.querySelectorAll('[data-step]')) button.addEventListener('click', () => {state.step = Number(button.dataset.step); render(true);});
  $('replay-back').addEventListener('click', () => {state.step = Math.max(0, state.step - 1); render(true);});
  $('replay-next').addEventListener('click', () => {
    if (state.step === 2) {state.selected = (state.selected + 1) % state.cases.length; state.step = 0;}
    else state.step++;
    render(true);
  });
  $('replay-retry').addEventListener('click', load);
  load();
})();
