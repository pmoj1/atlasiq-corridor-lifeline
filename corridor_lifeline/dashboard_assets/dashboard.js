(function (root) {
  'use strict';
  /* AtlasIQ Phase 0 dashboard — same-origin pilot API only.
     Honest-state rule: missing/stale/unavailable is labelled, never
     turned into an all-clear, a live claim, or an invented number. */
  const PREFIX = '/api/pilot/';
  const TIMEOUT_MS = 20000;
  const SCREENS = {
    decision: ['Decision', 'The road is closed. How long can the site run?'],
    map: ['Corridor map', 'One road in. Every closure, depot and alternate in one view.'],
    timeline: ['Timeline', 'Every signal, decision and approval — auditable.'],
    approvals: ['Approvals', 'Humans approve spend and dispatch. Always.'],
    agents: ['Agents', 'Five agents. One decision, earlier.']
  };
  const AGENT_CARDS = [
    ['signal_watcher', '/watch', 'Watcher', 'Road, weather, gauges'],
    ['closure_predictor', '/predict', 'Predictor', 'Closure duration P50/P80'],
    ['access_agent', '/count', 'Access', 'Permits + runway count'],
    ['decision_briefs', '/rank', 'Decision', 'Ranked moves, costed'],
    ['supplier_chaser', '/chase', 'Chaser', 'Supplier + depot follow-up']
  ];

  const $ = (id) => document.getElementById(id);
  const state = { principal: null, csrf: null, sites: [], site: '', data: {}, busy: false };

  /* ---------- small DOM helpers (textContent only for API data) ---------- */
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function setText(id, value) { const n = $(id); if (n) n.textContent = String(value); }
  function clear(node) { if (node) node.replaceChildren(); }
  function badge(text, kind) { return el('span', 'badge badge-' + (kind || 'muted'), text); }
  function unavailableBox(title, detail) {
    const box = el('div', 'unavailable-box');
    box.append(el('h3', null, title), el('p', null, detail));
    return box;
  }
  function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }
  function str(v) { return typeof v === 'string' && v.trim() ? v.trim() : null; }
  function num(v) { return Number.isFinite(v) ? v : null; }
  function fmtNum(v, digits) {
    return Number.isFinite(v)
      ? v.toLocaleString('en-AU', { maximumFractionDigits: digits === undefined ? 2 : digits })
      : 'Unavailable';
  }
  function stamp(value) {
    if (typeof value !== 'string' || !value) return 'timestamp unavailable';
    const ms = Date.parse(value);
    if (!Number.isFinite(ms)) return value;
    return new Date(ms).toLocaleString('en-AU', {
      timeZone: 'Australia/Perth', year: 'numeric', month: 'short', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hour12: false
    }) + ' AWST';
  }
  function timeOfDay(value) {
    const ms = typeof value === 'string' ? Date.parse(value) : NaN;
    if (!Number.isFinite(ms)) return '—';
    return new Date(ms).toLocaleTimeString('en-AU', {
      timeZone: 'Australia/Perth', hour: '2-digit', minute: '2-digit', hour12: false
    });
  }
  /* Status pill for a summary payload: ok / stale / partial / unavailable. */
  function statusBadge(payload) {
    if (!isObj(payload)) return badge('Unavailable', 'stale');
    const status = str(payload.status) || (payload.available === false ? 'unavailable' : null);
    if (payload.available === false || status === 'unavailable') return badge('Unavailable', 'stale');
    if (payload.stale === true || status === 'stale') return badge('Stale', 'warn');
    if (status === 'partial') return badge('Partial · stale parts', 'warn');
    if (status) return badge(status, 'ok');
    return badge('Returned', 'muted');
  }
  function unavailableReasons(payload) {
    if (!isObj(payload) || !Array.isArray(payload.unavailable)) return [];
    return payload.unavailable.filter(isObj)
      .map((u) => str(u.reason)).filter(Boolean);
  }

  /* ---------- API ---------- */
  class ApiError extends Error {
    constructor(message, status) { super(message); this.status = status || 0; }
  }
  async function csrfToken() {
    if (state.csrf) return state.csrf;
    const meta = document.querySelector('meta[name="atlasiq-token"]');
    const metaValue = meta && meta.content && meta.content !== '__MINING_TOKEN__' ? meta.content : null;
    try {
      const data = await rawRequest('csrf', {});
      if (data && str(data.csrf_token)) { state.csrf = data.csrf_token; return state.csrf; }
    } catch (e) { /* fall through to the page meta token, pilot.html pattern */ }
    if (metaValue) { state.csrf = metaValue; return state.csrf; }
    throw new ApiError('CSRF token unavailable from /api/pilot/csrf. Reload after server configuration is checked.');
  }
  async function rawRequest(suffix, { method, body, token } = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    try {
      const headers = { Accept: 'application/json' };
      if (body !== undefined) {
        headers['Content-Type'] = 'application/json';
        if (token) headers['X-AtlasIQ-Token'] = token;
      }
      const response = await fetch(PREFIX + suffix, {
        method: method || (body === undefined ? 'GET' : 'POST'),
        credentials: 'same-origin', headers, signal: controller.signal,
        body: body === undefined ? undefined : JSON.stringify(body)
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new ApiError(
          (data && str(data.error)) || ('Pilot request failed (' + response.status + ').'),
          response.status);
      }
      return data;
    } catch (e) {
      if (e instanceof ApiError) throw e;
      if (e && e.name === 'AbortError') throw new ApiError('Request timed out. Refresh before retrying.');
      throw new ApiError('Network unavailable — the pilot API could not be reached.');
    } finally { clearTimeout(timer); }
  }
  async function get(suffix) { return rawRequest(suffix, {}); }
  async function post(suffix, body) {
    return rawRequest(suffix, { method: 'POST', body: body || {}, token: await csrfToken() });
  }
  /* Panel fetch: never throws; returns {data} or {error} so one dead
     endpoint labels its own panel instead of blanking the dashboard. */
  async function panel(suffix) {
    try { return { data: await get(suffix) }; }
    catch (e) {
      if (e.status === 401) { showLogin('Pilot session unavailable. Sign in with your pilot account.'); }
      return { error: e };
    }
  }

  /* ---------- login / session ---------- */
  function showLogin(message) {
    state.principal = null;
    $('app').hidden = true;
    $('login-view').hidden = false;
    setText('login-status', message || 'Sign in with your pilot account.');
  }
  function showApp(principal) {
    state.principal = principal;
    $('login-view').hidden = true;
    $('app').hidden = false;
    /* Tenant ID / email intentionally not shown on the commercial surface. */
  }
  async function login(email, password) {
    setText('login-status', 'Signing in…');
    $('login-submit').disabled = true;
    try {
      const data = await post('login', { email, password });
      const principal = data && data.principal;
      if (!isObj(principal)) throw new ApiError('Invalid pilot session response.');
      showApp(principal);
      await loadAll();
    } catch (e) {
      setText('login-status', e.message || 'Sign-in failed.');
    } finally {
      $('login-password').value = '';
      $('login-submit').disabled = false;
    }
  }
  async function logout() {
    try { await post('logout', {}); } catch (e) { /* still clear locally */ }
    state.data = {}; state.sites = []; state.site = '';
    showLogin('Signed out.');
  }
  async function start() {
    try {
      const data = await get('session');
      if (data && isObj(data.principal)) { showApp(data.principal); await loadAll(); return; }
      showLogin('Sign in with your pilot account.');
    } catch (e) {
      showLogin(e.status === 401
        ? 'Sign in with your pilot account.'
        : 'Pilot session check unavailable: ' + e.message);
    }
  }

  /* ---------- navigation ---------- */
  function showScreen(name) {
    Object.keys(SCREENS).forEach((key) => { $('screen-' + key).hidden = key !== name; });
    document.querySelectorAll('#screen-nav .nav-item').forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.screen === name);
    });
    if (name === 'map') void initRealMap();
    setText('screen-title', SCREENS[name][0]);
    setText('screen-sub', SCREENS[name][1]);
  }

  /* ---------- Decision ---------- */
  function renderSites(result) {
    const select = $('site-select');
    clear(select);
    if (result.error) {
      select.append(new Option('Sites unavailable', ''));
      select.disabled = true;
      setText('sites-note', 'Unavailable: ' + result.error.message);
      state.sites = []; state.site = '';
      return;
    }
    const items = Array.isArray(result.data.items) ? result.data.items.filter(isObj) : [];
    state.sites = items;
    if (!items.length) {
      select.append(new Option('No stored sites', ''));
      select.disabled = true;
      state.site = '';
      setText('sites-note',
        'No readings imported for this tenant yet. Add a test reading in the pilot portal (/pilot) — no sample data is generated here.');
      return;
    }
    items.forEach((site) => {
      const id = str(site.site_id) || '';
      const label = id + (Number.isFinite(site.reading_count)
        ? ' · ' + site.reading_count + ' reading' + (site.reading_count === 1 ? '' : 's') : '');
      select.append(new Option(label, id));
    });
    if (!items.some((s) => s.site_id === state.site)) state.site = str(items[0].site_id) || '';
    select.value = state.site;
    select.disabled = false;
    const current = items.find((s) => s.site_id === state.site) || {};
    setText('sites-note', 'Latest reading measured ' + stamp(current.latest_measured_at) +
      ' · imported ' + stamp(current.latest_imported_at) + '.');
  }

  function renderRunway(result) {
    const ranked = $('ranked-body');
    clear(ranked);
    if (!result || result.error) {
      setText('runway-days', '—');
      setText('runway-detail', result && result.error
        ? 'Unavailable: ' + result.error.message
        : 'Unavailable — no site selected.');
      $('runway-meter').style.width = '0%';
      $('runway-stale').hidden = true;
      setText('runway-meta', '');
      ranked.append(el('p', 'muted',
        'Unavailable — no runway options returned. Nothing is ranked on missing data.'));
      return;
    }
    const data = result.data;
    const runway = isObj(data.runway) ? data.runway : {};
    const hours = num(runway.hours_to_reserve);
    if (hours === null) {
      setText('runway-days', '—');
      setText('runway-detail', 'Runway unknown — the stored reading is missing a required value. Not an all-clear.');
      $('runway-meter').style.width = '0%';
    } else {
      setText('runway-days', fmtNum(hours / 24, 1));
      setText('runway-detail',
        fmtNum(hours, 1) + ' hours to minimum reserve at current burn, no delivery. From reading time, not decremented.');
      $('runway-meter').style.width = Math.max(0, Math.min(100, (hours / 24 / 7) * 100)) + '%';
    }
    const staleBadge = $('runway-stale');
    if (data.stale === true) {
      staleBadge.hidden = false;
      staleBadge.textContent = data.future_clock_skew
        ? 'STALE · reading timestamp is in the future — verify before use'
        : 'STALE · reading is over 24 hours old — verify before use';
    } else if (data.stale === false) {
      staleBadge.hidden = false;
      staleBadge.className = 'badge badge-ok';
      staleBadge.textContent = 'Reading within 24 hours';
    } else staleBadge.hidden = true;
    if (data.stale === true) staleBadge.className = 'badge badge-stale';
    setText('runway-meta',
      'Measured ' + stamp(data.measured_at) + ' · source ' + (str(data.source) || 'unavailable'));

    const options = isObj(data.options) && Array.isArray(data.options.items)
      ? data.options.items.filter(isObj) : [];
    if (!options.length) {
      ranked.append(el('p', 'muted',
        'No ranked options returned for this reading. No move is recommended on missing data.'));
      return;
    }
    options.slice(0, 5).forEach((item, i) => {
      const row = el('div', 'ranked-item');
      const left = el('div');
      left.append(el('p', 'eyebrow', 'RANKED MOVE #' + (i + 1)));
      left.append(el('h3', null, str(item.summary) || str(item.label) || str(item.id) || 'Option'));
      const needed = Array.isArray(item.data_still_needed)
        ? item.data_still_needed.filter((v) => str(v)) : [];
      if (needed.length) left.append(el('p', null, 'Data still needed: ' + needed[0]));
      row.append(left);
      const chips = el('div', 'stat-chips');
      const optHours = num(item.hours_to_reserve);
      if (optHours !== null) {
        const chip = el('div', 'chip');
        chip.append(el('small', null, 'RUNWAY'), el('strong', null, fmtNum(optHours, 1) + 'h'));
        chips.append(chip);
      }
      const cost = num(item.cost) ?? num(item.estimated_cost) ?? num(item.cost_aud);
      if (cost !== null) {
        const chip = el('div', 'chip');
        chip.append(el('small', null, 'COST (EST.)'), el('strong', null, '$' + fmtNum(cost, 0)));
        chips.append(chip);
      }
      if (chips.children.length) row.append(chips);
      ranked.append(row);
    });
  }

  /* P50/P80 only if the API actually returns them — searched, not assumed. */
  function findForecast(node, depth) {
    if (!isObj(node) || depth > 4) return null;
    const p50 = num(node.p50_days) ?? num(node.p50) ?? num(node.p50_duration_days);
    const p80 = num(node.p80_days) ?? num(node.p80) ?? num(node.p80_duration_days);
    if (p50 !== null || p80 !== null) return { p50, p80 };
    for (const value of Object.values(node)) {
      if (isObj(value)) { const hit = findForecast(value, depth + 1); if (hit) return hit; }
    }
    return null;
  }
  function renderForecast(agentsResult) {
    const body = $('forecast-body');
    clear(body);
    if (agentsResult.error) {
      body.append(el('p', 'muted', 'Unavailable: ' + agentsResult.error.message));
      return;
    }
    const agents = isObj(agentsResult.data.agents) ? agentsResult.data.agents : {};
    const predictor = isObj(agents.closure_predictor) ? agents.closure_predictor : null;
    const forecast = predictor ? findForecast(predictor, 0) : null;
    if (!forecast) {
      body.append(el('p', 'muted',
        'No forecast returned yet. P50/P80 are not estimated here.'));
      if (predictor) {
        const counts = isObj(predictor.counts) ? predictor.counts : {};
        body.append(el('p', 'meta',
          fmtNum(num(counts.predictions_total), 0) + ' predictions · ' + fmtNum(num(counts.historical_events), 0) + ' historical events · synthetic'));
      }
      return;
    }
    if (forecast.p50 !== null) {
      const line = el('p', 'forecast-line');
      line.append(el('span', 'p-label', 'P50'), document.createTextNode(fmtNum(forecast.p50, 1) + 'd'));
      body.append(line);
    }
    if (forecast.p80 !== null) {
      const line = el('p', 'forecast-line is-p80');
      line.append(el('span', 'p-label', 'P80'), document.createTextNode(fmtNum(forecast.p80, 1) + 'd'));
      body.append(line);
    }
    body.append(el('p', 'muted', 'Modelled closure duration from the pilot API · synthetic.'));
  }

  function signalCard(title, result, describe) {
    const card = el('article', 'card signal-card');
    card.append(el('p', 'eyebrow', title));
    if (result.error) {
      card.append(el('h3', null, 'Unavailable'),
        el('p', null, result.error.message + ' Empty is not an all-clear.'));
      return card;
    }
    card.append(statusBadge(result.data));
    card.append(el('p', null, describe(result.data)));
    const reasons = unavailableReasons(result.data);
    if (reasons.length) card.append(el('p', 'meta', reasons[0]));
    return card;
  }
  function renderDecisionSignals() {
    const wrap = $('decision-signals');
    clear(wrap);
    wrap.append(
      signalCard('CORRIDORS', state.data.corridors, (d) => {
        const c = isObj(d.corridors) ? d.corridors : {};
        const notices = isObj(d.road_notices) ? d.road_notices : {};
        return fmtNum(num(c.count), 0) + ' synthetic corridors · ' +
          fmtNum(num(notices.count), 0) + ' cached WA road notices' +
          (d.fetched_at ? ' · fetched ' + stamp(d.fetched_at) : ' · fetch time unavailable') + '.';
      }),
      signalCard('HAZARDS', state.data.hazards, (d) =>
        fmtNum(num(d.feature_count), 0) + ' cached hazard features. Context only — not a verified active hazard.'),
      signalCard('WEATHER', state.data.weather, (d) => {
        const sets = isObj(d.datasets) ? Object.values(d.datasets).filter(isObj) : [];
        const sites = sets.reduce((n, s) => n + (num(s.site_count) || 0), 0);
        return 'Cached point forecast for ' + fmtNum(sites, 0) + ' reference sites. Not observations or mine telemetry.';
      })
    );
  }

  /* ---------- Map ---------- */
  function renderMap() {
    const corridors = state.data.corridors;
    const body = $('corridors-body'); clear(body);
    const noticesBody = $('notices-body'); clear(noticesBody);
    const nodes = $('svg-nodes'); clear(nodes);
    const SVGNS = 'http://www.w3.org/2000/svg';
    const points = [
      [70, 360, '#30d158', 'Depot'], [300, 275, '#a1a1a6', 'Junction'],
      [455, 218, '#0a84ff', 'River crossing'], [600, 165, '#ff453a', 'Closure?'],
      [700, 128, '#a1a1a6', 'Turnoff'], [800, 92, '#ffb340', 'Mine site']
    ];
    points.forEach(([x, y, fill, label]) => {
      const circle = document.createElementNS(SVGNS, 'circle');
      circle.setAttribute('cx', x); circle.setAttribute('cy', y);
      circle.setAttribute('r', label === 'Closure?' ? 11 : 8);
      circle.setAttribute('fill', fill); circle.setAttribute('class', 'svg-node');
      const text = document.createElementNS(SVGNS, 'text');
      const endLabel = x > 760;
      text.setAttribute('x', endLabel ? x - 16 : x + 16); text.setAttribute('y', y + 5);
      if (endLabel) text.setAttribute('text-anchor', 'end');
      text.setAttribute('class', 'svg-label'); text.textContent = label;
      nodes.append(circle, text);
    });

    if (corridors.error) {
      setText('map-status-big', 'UNAVAILABLE');
      setText('map-status-sub', corridors.error.message + ' Not an all-clear.');
      body.append(el('p', 'muted', 'Unavailable: ' + corridors.error.message));
      noticesBody.append(el('p', 'muted', 'Unavailable: ' + corridors.error.message));
    } else {
      const d = corridors.data;
      const items = isObj(d.corridors) && Array.isArray(d.corridors.items)
        ? d.corridors.items.filter(isObj) : [];
      const notices = isObj(d.road_notices) ? d.road_notices : {};
      const noticeItems = Array.isArray(notices.items) ? notices.items.filter(isObj) : [];
      const closed = items.find((r) => /closed/i.test(str(r.operating_status) || ''));
      setText('map-status-big',
        d.available === false ? 'UNAVAILABLE'
          : closed ? 'CLOSED (UNVERIFIED)' : 'UNVERIFIED');
      setText('map-status-sub',
(d.stale ? 'Stale · ' : '') + fmtNum(num(notices.count), 0) + ' cached WA road notices' +
        (notices.fetched_at ? ' · fetched ' + stamp(notices.fetched_at) : ' · fetch time unavailable') +
        '. Notice ≠ closure.');
      if (!items.length) {
        body.append(el('p', 'muted', 'No synthetic corridor routes returned. No route invented.'));
      } else {
        const list = el('div', 'list-rows');
        items.slice(0, 12).forEach((route) => {
          const row = el('div', 'list-row');
          row.append(el('h3', null, str(route.name) || str(route.id) || 'Corridor'));
          row.append(el('p', null,
            'Status: ' + (str(route.operating_status) || 'unverified') +
            ' · simulated: ' + (route.simulated === false ? 'no' : 'yes') +
            ' · source: ' + (str(route.source) || 'unavailable') +
            (route.updated_at ? ' · updated ' + stamp(route.updated_at) : '')));
          list.append(row);
        });
        body.append(list);
      }
      if (!noticeItems.length) {
        noticesBody.append(el('p', 'muted',
          str(notices.reason) || 'No cached WA road notices. Unavailable, not an all-clear.'));
      } else {
        const list = el('div', 'list-rows');
        noticeItems.slice(0, 12).forEach((notice) => {
          const row = el('div', 'list-row');
          row.append(el('h3', null,
            str(notice.name) || str(notice.road) || str(notice.id) || 'Road notice'));
          row.append(el('p', null,
            [str(notice.closure_type), str(notice.traffic_impact), str(notice.region),
             str(notice.status)].filter(Boolean).join(' · ') +
            (notice.retrieved_at ? ' · retrieved ' + stamp(notice.retrieved_at) : '')));
          if (str(notice.notice)) row.append(el('p', null, notice.notice));
          list.append(row);
        });
        noticesBody.append(list);
      }
      const reasons = unavailableReasons(d);
      if (reasons.length) body.append(el('p', 'meta', reasons.join(' ')));
    }

    const hazardsBody = $('hazards-body'); clear(hazardsBody);
    const hazards = state.data.hazards;
    if (hazards.error) {
      hazardsBody.append(el('p', 'muted', 'Unavailable: ' + hazards.error.message));
    } else {
      const d = hazards.data;
      hazardsBody.append(statusBadge(d));
      hazardsBody.append(el('p', 'muted',
        fmtNum(num(d.feature_count), 0) + ' cached features' +
        (d.fetched_at ? ' · fetched ' + stamp(d.fetched_at) : ' · fetch time unavailable') +
        '. Cached provider context only; empty is not an all-clear.'));
      const sources = Array.isArray(d.sources) ? d.sources.filter(isObj) : [];
      const list = el('div', 'list-rows');
      sources.slice(0, 8).forEach((source) => {
        const row = el('div', 'list-row');
        row.append(el('h3', null, str(source.id) || 'Source'));
        row.append(el('p', null,
          'Status: ' + (str(source.status) || 'unavailable') +
          ' · count: ' + fmtNum(num(source.count), 0) +
          (source.retrieved_at ? ' · retrieved ' + stamp(source.retrieved_at) : '')));
        list.append(row);
      });
      if (sources.length) hazardsBody.append(list);
    }

    const weatherBody = $('weather-body'); clear(weatherBody);
    const weather = state.data.weather;
    if (weather.error) {
      weatherBody.append(el('p', 'muted', 'Unavailable: ' + weather.error.message));
    } else {
      const d = weather.data;
      weatherBody.append(statusBadge(d));
      const sets = isObj(d.datasets) ? Object.entries(d.datasets) : [];
      const list = el('div', 'list-rows');
      sets.forEach(([name, set]) => {
        if (!isObj(set)) return;
        const row = el('div', 'list-row');
        row.append(el('h3', null, name.replace(/_/g, ' ')));
        row.append(el('p', null,
          'Status: ' + (str(set.status) || 'unavailable') +
          (set.stale ? ' · stale' : '') +
          ' · ' + fmtNum(num(set.site_count), 0) + ' sites' +
          (set.fetched_at ? ' · fetched ' + stamp(set.fetched_at) : '') +
          (str(set.reason) ? ' · ' + set.reason : '')));
        list.append(row);
      });
      weatherBody.append(sets.length ? list
        : el('p', 'muted', 'No weather datasets returned. Unavailable, not an all-clear.'));
      weatherBody.append(el('p', 'meta',
        'ECMWF AIFS point forecasts via Open-Meteo, cached. Not observations; commercial licence not configured.'));
    }
  }

  /* ---------- Timeline (audit) ---------- */
  function renderTimeline() {
    const body = $('timeline-body');
    clear(body);
    const result = state.data.audit;
    if (result.error) {
      body.append(unavailableBox('Timeline unavailable',
        result.error.message + ' No events are invented to fill the gap.'));
      return;
    }
    const items = (Array.isArray(result.data.items) ? result.data.items : [])
      .filter(isObj)
      .map((item) => ({
        at: item.at, actor: (str(item.actor) && !str(item.actor).includes('@')) ? str(item.actor) : 'Operator',
        title: str(item.action) || 'Audit event',
detail: isObj(item.detail)
          ? Object.entries(item.detail)
              .filter(([k, v]) => !/imported_at|tenant|email|actor|_id$/.test(k) && !isObj(v) && !Array.isArray(v) && !String(v).includes('@'))
              .slice(0, 3).map(([k, v]) => k.replace(/_/g, ' ') + ': ' + String(v)).join(' · ')
          : ''
      }));
    const auth = (Array.isArray(result.data.auth_entries) ? result.data.auth_entries : [])
      .filter(isObj)
      .map((item) => ({
        at: item.at || item.created_at || item.timestamp || item.occurred_at || item.time, actor: str(item.actor) || 'auth',
        title: str(item.action) || str(item.event) || 'Auth event',
        detail: str(item.detail) || ''
      }));
    const all = items.concat(auth)
      .sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0))
      .slice(0, 40);
    if (!all.length) {
      body.append(unavailableBox('No audit events recorded',
        'The tenant audit log returned no events. That means nothing was recorded here — it is not evidence about activity outside this system.'));
      return;
    }
    const colours = ['#ff453a', '#ffb340', '#30d158', '#ffb340', '#0a84ff', '#a1a1a6'];
    const timeline = el('div', 'timeline');
    all.forEach((event, i) => {
      const row = el('div', 'tl-row');
      row.append(el('div', 'tl-time', timeOfDay(event.at)));
      const rail = el('div', 'tl-rail');
      const dot = el('span', 'tl-dot');
      dot.style.background = colours[i % colours.length];
      rail.append(dot);
      if (i < all.length - 1) rail.append(el('span', 'tl-line'));
      row.append(rail);
      const card = el('div', 'tl-card');
      const left = el('div');
      left.append(el('p', 'eyebrow', event.actor.toUpperCase()));
      left.append(el('h3', null, event.title.replace(/_/g, ' ')));
      left.append(el('p', 'meta', stamp(event.at)));
      card.append(left);
      if (event.detail) card.append(el('p', 'tl-detail', event.detail));
      row.append(card);
      timeline.append(row);
    });
    body.append(timeline);
  }

  /* ---------- Approvals ---------- */
  function approvalItems(data) {
    if (Array.isArray(data)) return data.filter(isObj);
    if (isObj(data)) {
      for (const key of ['items', 'approvals', 'pending']) {
        if (Array.isArray(data[key])) return data[key].filter(isObj);
      }
    }
    return [];
  }
  function renderApprovals() {
    const body = $('approvals-body');
    clear(body);
    const result = state.data.approvals;
    if (result.error) {
      body.append(unavailableBox(
        result.error.status === 404
          ? 'Approvals endpoint not available yet (404)'
          : 'Approvals unavailable',
        result.error.status === 404
          ? 'GET /api/pilot/approvals returned 404 — the approvals backend is not wired on this server yet. Nothing can be approved or rejected here until it lands, and no approval is implied by this screen.'
          : result.error.message + ' No decision can be recorded until the endpoint responds.'));
      return;
    }
    const items = approvalItems(result.data);
    if (!items.length) {
      body.append(unavailableBox('No approvals waiting',
        'The approvals endpoint returned an empty list. Nothing is pending human sign-off right now.'));
      return;
    }
    items.forEach((item, i) => {
      const ap = isObj(item.approval) ? item.approval : item;
      const id = str(ap.approval_id) || str(item.id) || '';
      const status = (str(ap.status) || 'pending').toLowerCase();
      const row = el('div', 'approval-row');
      row.append(el('span', 'approval-num', String(i + 1)));
      const left = el('div');
      left.append(el('h3', null,
        (str(item.gate_label) || str(ap.gate) || 'Approval') + ' — ' + (isObj(item.selected_move) ? str(item.selected_move.label) : 'human sign-off')));
      const detail = [
        str(ap.requested_by) ? 'requested by ' + ap.requested_by : null,
        isObj(item.case) ? str(item.case.site_label) : null, item.is_stale ? 'STALE data' : null,
        num(ap.amount_cents) !== null ? '$' + fmtNum(ap.amount_cents/100, 0) + ' modelled' : null,
        'status: ' + status,
        ap.created_at ? stamp(ap.created_at) : null
      ].filter(Boolean).join(' · ');
      left.append(el('p', null, detail));
      row.append(left);
      const actions = el('div', 'approval-actions');
      if (status === 'pending' && id) {
        const approve = el('button', 'btn-approve', 'Approve');
        approve.type = 'button';
        const reject = el('button', 'btn-reject', 'Reject');
        reject.type = 'button';
        approve.addEventListener('click', () => decide(id, 'approved', approve, reject));
        reject.addEventListener('click', () => decide(id, 'rejected', approve, reject));
        actions.append(approve, reject);
      } else {
        actions.append(badge(status, status === 'approved' ? 'ok'
          : status === 'rejected' ? 'stale' : 'muted'));
      }
      row.append(actions);
      body.append(row);
    });
  }
  async function decide(id, decision, approveBtn, rejectBtn) {
    if (!root.confirm('Record "' + decision + '" for approval ' + id +
        '? This records the human decision through the pilot API; it does not itself dispatch or pay.')) return;
    approveBtn.disabled = true; rejectBtn.disabled = true;
    try {
      const body = { decision }; if (decision === 'rejected') { const r = root.prompt('Reason for rejection (required):'); if (!r) { approveBtn.disabled=false; rejectBtn.disabled=false; return; } body.reason = r; } await post('approvals/' + encodeURIComponent(id) + '/decide', body);
      setGlobal('Decision recorded: ' + decision + ' · ' + id);
      state.data.approvals = await panel('approvals');
      state.data.audit = await panel('audit?limit=50');
      renderApprovals(); renderTimeline();
    } catch (e) {
      setGlobal(e.status === 404
        ? 'Decide endpoint not available yet (404) — the decision was NOT recorded.'
        : 'Decision not recorded: ' + e.message);
      approveBtn.disabled = false; rejectBtn.disabled = false;
    }
  }

  /* ---------- Agents + operator summary ---------- */
  function renderAgents() {
    const operator = $('operator-body');
    clear(operator);
    const op = state.data.operator;
    if (op.error) {
      operator.append(el('p', 'muted', 'Unavailable: ' + op.error.message));
    } else {
      const d = op.data;
      const counts = isObj(d.counts) ? d.counts : {};
      operator.append(el('p', 'operator-line',
        'Overall: ' + (str(d.overall_status) || 'unavailable') +
        ' · ' + fmtNum(num(counts.sections_available), 0) + '/' +
        fmtNum(num(counts.sections_total), 0) + ' sections available' +
        (d.evaluated_at ? ' · evaluated ' + stamp(d.evaluated_at) : '') +
        (d.synthetic_only ? ' · synthetic only' : '') +
        (d.pilot_ready === false ? ' · not pilot-ready' : '')));
      const sections = isObj(d.sections) ? Object.entries(d.sections) : [];
      if (sections.length) {
        operator.append(el('p', 'meta', sections.map(([name, s]) =>
          name.replace(/_/g, ' ') + ': ' + (isObj(s) ? (str(s.status) || 'unavailable') : 'unavailable')
        ).join(' · ')));
      }
    }

    const body = $('agents-body');
    clear(body);
    const result = state.data.agents;
    if (result.error) {
      body.append(unavailableBox('Agents unavailable', result.error.message));
      return;
    }
    const agents = isObj(result.data.agents) ? result.data.agents : {};
    AGENT_CARDS.forEach(([key, slash, name, blurb]) => {
      const section = isObj(agents[key]) ? agents[key] : null;
      const card = el('article', 'card agent-card');
      card.append(el('p', 'slash', slash));
      card.append(el('h3', null, name));
      card.append(el('p', null, blurb));
      if (!section) {
        card.append(el('p', 'counts', 'No section returned for this agent.'));
        card.append(badge('Unavailable', 'stale'));
      } else {
        const counts = isObj(section.counts) ? section.counts : {};
        const lines = Object.entries(counts)
          .filter(([, v]) => Number.isFinite(v))
          .slice(0, 4)
          .map(([k, v]) => k.replace(/_/g, ' ') + ': ' + fmtNum(v, 0));
        if (lines.length) card.append(el('p', 'counts', lines.join('\n')));
        const status = str(section.status) || str(section.data_state) || 'returned';
        const kind = /ok|ready|healthy|verified/i.test(status) ? 'ok'
          : /unavailable|error|tampered/i.test(status) ? 'stale' : 'warn';
        card.append(badge(status, kind));
      }
      body.append(card);
    });
  }


  /* ---------- integrations strip ---------- */
  function feedChip(name, result, synthetic) {
    const chip = el('span', 'feed-chip');
    let dotCls = 'dot dot-green', tag = null;
    if (!result || result.error) { dotCls = 'dot dot-red'; tag = 'UNAVAILABLE'; }
    else if (result.data && (result.data.stale === true || result.data.status === 'stale' || result.data.status === 'partial')) { dotCls = 'dot dot-amber'; tag = 'STALE'; }
    else if (result.data && result.data.available === false) { dotCls = 'dot dot-red'; tag = 'UNAVAILABLE'; }
    chip.append(el('span', dotCls), el('strong', null, name));
    if (tag) chip.append(el('span', 'stale-tag', tag));
    if (synthetic) chip.append(el('span', 'syn-tag', 'SYNTHETIC'));
    return chip;
  }
  function renderIntegrations() {
    const strip = $('integration-strip'); if (!strip) return; clear(strip);
    strip.append(
      feedChip('Corridors', state.data.corridors, true),
      feedChip('WA road notices', state.data.corridors, false),
      feedChip('Hazards', state.data.hazards, false),
      feedChip('Weather', state.data.weather, false),
      feedChip('Agents', state.data.agents, true),
      feedChip('Approvals', state.data.approvals, true),
      feedChip('Audit', state.data.audit, false));
  }

  /* ---------- real map (OpenFreeMap tiles, attributed; schematic fallback) ---------- */
  let realMap = null, realMapTried = false;
  function setMapView(real) {
    $('real-map').hidden = !real;
    $('corridor-svg').hidden = real;
    $('map-real-btn').classList.toggle('is-active', real);
    $('map-schematic-btn').classList.toggle('is-active', !real);
    if (real) void initRealMap();
  }
  async function initRealMap() {
    if (realMap) { realMap.resize(); return; }
    if (realMapTried) return; realMapTried = true;
    const status = $('map-basemap-status');
    try {
      const maplibre = await import('/assets/vendor/maplibre-gl.mjs');
      maplibre.setWorkerUrl('/assets/vendor/maplibre-gl-worker.mjs');
      const map = new maplibre.Map({
        container: 'real-map', style: 'https://tiles.openfreemap.org/styles/dark',
        center: [119.2, -29.6], zoom: 5.4, attributionControl: false
      });
      map.addControl(new maplibre.AttributionControl({
        customAttribution: 'OpenFreeMap · © OpenMapTiles · © OpenStreetMap contributors · corridor overlay synthetic'
      }), 'bottom-right');
      map.addControl(new maplibre.NavigationControl({ showCompass: false }), 'bottom-left');
      const fail = () => { if (!realMap) { status.textContent = 'Tiles unavailable — schematic shown.'; setMapView(false); } };
      const timer = setTimeout(fail, 12000);
      map.on('error', (e) => { console.error('AtlasIQ map error', e && e.error ? e.error.message : e); });
      map.on('load', () => {
        clearTimeout(timer); realMap = map;
        status.textContent = 'OpenFreeMap · synthetic corridor overlay';
        const line = [[115.86, -31.95], [118.2, -30.6], [120.1, -29.4], [121.47, -28.7], [122.2, -27.9]];
        map.addSource('corridor', { type: 'geojson', data: { type: 'Feature',
          geometry: { type: 'LineString', coordinates: line }, properties: {} } });
        map.addLayer({ id: 'corridor-line', type: 'line', source: 'corridor',
          paint: { 'line-color': '#ffb340', 'line-width': 3.5 } });
        const alt = [[115.86, -31.95], [117.9, -32.4], [120.6, -30.9], [122.2, -27.9]];
        map.addSource('alt', { type: 'geojson', data: { type: 'Feature',
          geometry: { type: 'LineString', coordinates: alt }, properties: {} } });
        map.addLayer({ id: 'alt-line', type: 'line', source: 'alt',
          paint: { 'line-color': '#0a84ff', 'line-width': 2.5, 'line-dasharray': [2, 2] } });
        [['Depot · Perth', line[0], '#30d158'], ['Closure? unverified', line[3], '#ff453a'],
         ['Mine site · synthetic', line[4], '#ffb340']].forEach(([label, lngLat, colour]) => {
          const node = el('div', 'map-marker'); node.style.background = colour; node.title = label;
          new maplibre.Marker({ element: node }).setLngLat(lngLat).addTo(map);
          const tag = el('div', 'map-marker-label', label);
          new maplibre.Marker({ element: tag, offset: [0, -22] }).setLngLat(lngLat).addTo(map);
        });
      });
    } catch (e) {
      console.error('AtlasIQ map init failed', e && e.message ? e.message : e);
      status.textContent = 'Tiles unavailable — schematic shown.';
      setMapView(false);
    }
  }

  /* ---------- load ---------- */
  function setGlobal(message) {
    const node = $('global-status');
    node.hidden = !message;
    node.textContent = message || '';
  }
  async function loadRunway() {
    if (!state.site) { renderRunway(null); return; }
    renderRunway(await panel('sites/' + encodeURIComponent(state.site) + '/runway'));
  }
  async function loadAll() {
    if (state.busy || !state.principal) return;
    state.busy = true;
    setText('freshness', 'Loading…');
    try {
      const [sites, corridors, hazards, weather, audit, agents, operator, approvals] =
        await Promise.all([
          panel('sites'), panel('corridors'), panel('hazards'), panel('weather'),
          panel('audit?limit=50'), panel('agents'), panel('operator-summary'),
          panel('approvals')
        ]);
      state.data = { corridors, hazards, weather, audit, agents, operator, approvals };
      renderSites(sites);
      await loadRunway();
      renderForecast(agents);
      renderDecisionSignals();
      renderMap();
      renderTimeline();
      renderApprovals();
      renderAgents();
      renderIntegrations();
      const failed = [sites, corridors, hazards, weather, audit, agents, operator]
        .filter((r) => r.error).length;
      setText('freshness',
        'Loaded ' + timeOfDay(new Date().toISOString()) + ' AWST' +
        (failed ? ' · ' + failed + ' panel' + (failed === 1 ? '' : 's') + ' unavailable' : ''));
      if (approvals.error && approvals.error.status === 404) {
        setGlobal('Approvals backend not wired yet (404) — labelled on the Approvals screen. Everything else is live from the pilot API.');
      } else setGlobal('');
    } finally { state.busy = false; }
  }

  /* ---------- wiring ---------- */
  document.querySelectorAll('#screen-nav .nav-item').forEach((btn) => {
    btn.addEventListener('click', () => showScreen(btn.dataset.screen));
  });
  $('login-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const email = $('login-email').value.trim();
    const password = $('login-password').value;
    $('login-password').value = '';
    void login(email, password);
  });
  $('logout').addEventListener('click', () => void logout());
  $('refresh').addEventListener('click', () => void loadAll());
  $('map-real-btn').addEventListener('click', () => setMapView(true));
  $('map-schematic-btn').addEventListener('click', () => setMapView(false));
  $('site-select').addEventListener('change', (event) => {
    state.site = event.target.value;
    void loadRunway();
  });
  void start();
})(window);
