'use strict';
/* Bounded walkthrough/reconstruction state machine. Reported outcomes never enter the rule. */
(function () {
  const simulatedRain = Object.freeze([0, 8, 12, 22, 31, 6, 0]);
  const threshold = 60;
  const regionalData = typeof module !== 'undefined' && module.exports ? require('./sissingue-regional.js') : globalThis.AtlasIQSissingueRegionalData;
  function evaluate(values, step) {
    if (!Number.isInteger(step) || step < 0 || step > values.length) throw new Error('Invalid step');
    if (step < 3) return {status: 'insufficient', total: null};
    const window = values.slice(step - 3, step);
    if (window.some(v => typeof v !== 'number' || !Number.isFinite(v) || v < 0)) return {status: 'unknown', total: null};
    const total = window.reduce((a, b) => a + b, 0);
    return {status: total >= threshold ? 'review' : 'below', total};
  }
  function stateAt(step, values = simulatedRain) {
    const current = evaluate(values, step);
    let first = null;
    for (let i = 3; i <= step; i++) if (evaluate(values, i).status === 'review') { first = i; break; }
    return {step, current, first, complete: step === values.length};
  }
  const api = Object.freeze({simulatedRain, threshold, evaluate, stateAt, regionalData});
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof document === 'undefined') return;
  let step = 0, timer = null, mode = 'illustrative';
  const series = () => mode === 'regional' ? (regionalData?.rows || []).map(row => row.rainfall_mm) : simulatedRain;
  const el = id => document.getElementById(id);
  function setupValueCase() {
    const valueModel = globalThis.AtlasIQSissingueValue;
    const fields = ['tonnes', 'grade', 'unitCost', 'preparationCost', 'softwareCost', 'royaltyPct'];
    const currency = value => `${value < 0 ? '−' : ''}US$${Math.round(Math.abs(value)).toLocaleString('en-US')}`;
    const number = (value, digits = 0) => value.toLocaleString('en-US', {maximumFractionDigits: digits});
    let selected = 'base', result = null, flowStep = 0, flowTimer = null;
    const stageTitles = ['A weather signal needs an operating response.', 'Review the ore-supply exposure.', 'Compare the proposed preparation with reported feed.', 'Preposition suitable feed while access permits.', 'Preserve feed grade on the same processed tonnes.', 'Count the value after every extra cost.'];
    function haltFlow() { clearInterval(flowTimer); flowTimer = null; }
    function readInputs() {
      const input = {};
      for (const field of fields) {
        const raw = String(el('assume-' + field).value).trim();
        if (raw === '') throw new Error('Complete every assumption to calculate a value. Blank inputs remain unknown.');
        input[field] = Number(raw);
      }
      return input;
    }
    function renderFlow() {
      el('flow-title').textContent = stageTitles[flowStep];
      const copies = [
        'Press Play to follow the assumed decision and see where the financial benefit comes from.',
        'AtlasIQ links a weather concern to Fimbiasso ore deliveries and the processing blend. This is an illustrative planning step, not a verified 2023 early warning.',
        'The operator checks suitable ore, haulage capacity, storage, safety and approvals. The plan should proceed only if its expected additional value exceeds all extra costs.',
        result ? `This selected scenario prepares ${number(result.tonnes)} tonnes before access is restricted. That quantity is assumed available; the historical site records do not establish it.` : 'Complete the assumptions to compare a feed-preparation plan.',
        result ? `The same tonnes are processed. The assumed grade improvement protects ${number(result.protectedOunces, 1)} additional ounces at the reported recovery rate. This does not restore lost throughput.` : 'The financial effect remains unknown while inputs are incomplete.',
        result ? `Additional gold value of ${currency(result.grossRevenue)}, less ${currency(result.totalIncrementalCost)} of incremental costs, gives ${currency(result.netContribution)} in modeled quarterly contribution. This is not a measured historical saving.` : 'No financial conclusion is calculated from missing assumptions.'
      ];
      el('flow-copy').textContent = copies[flowStep];
      el('flow-status').textContent = flowTimer ? 'Playing · assumed decision' : flowStep === 5 ? 'Scenario complete' : flowStep ? 'Paused' : 'Ready';
      el('flow-progress').value = flowStep;
      el('flow-play').disabled = !result || !!flowTimer || flowStep === 5;
      el('flow-next').disabled = !result || flowStep === 5;
      el('flow-pause').disabled = !flowTimer;
      for (let i = 1; i <= 5; i++) {
        el('flow-stage-' + i).classList.toggle('current', i === flowStep);
        el('flow-stage-' + i).classList.toggle('complete', i < flowStep);
        if (i === flowStep) el('flow-stage-' + i).setAttribute('aria-current', 'step');
        else el('flow-stage-' + i).removeAttribute('aria-current');
      }
    }
    function calculateValue() {
      haltFlow(); flowStep = 0;
      try {
        if (!valueModel) throw new Error('Financial model unavailable. No savings estimate is shown.');
        result = valueModel.calculate(readInputs());
        el('value-error').hidden = true;
        el('benefit-title').textContent = result.netContribution < 0 ? 'Potential net quarterly cost' : 'Potential net quarterly benefit';
        el('net-benefit').textContent = currency(result.netContribution);
        el('net-benefit').classList.toggle('negative', result.netContribution < 0);
        el('benefit-summary').textContent = `${selected === 'custom' ? 'Your assumptions' : selected === 'base' ? 'Base illustration' : selected === 'downside' ? 'Limited-execution illustration' : 'Stronger-execution illustration'}: ${number(result.protectedOunces, 1)} additional ounces in the quarter, after ${currency(result.totalIncrementalCost)} in incremental costs.`;
        el('gross-value').textContent = currency(result.grossRevenue);
        el('royalty-cost').textContent = '−' + currency(result.royaltyCost);
        el('haulage-cost').textContent = '−' + currency(result.variableCost);
        el('preparation-cost').textContent = '−' + currency(result.preparationCost);
        el('software-cost').textContent = '−' + currency(result.softwareCost);
        el('net-value').textContent = currency(result.netContribution);
        el('net-value').classList.toggle('negative', result.netContribution < 0);
        el('protected-ounces').textContent = number(result.protectedOunces, 1) + ' oz';
        el('breakeven-tonnes').textContent = result.breakevenTonnes === null ? 'Not achievable' : number(Math.ceil(result.breakevenTonnes)) + ' t';
        const caps = [];
        if (result.tonnesCapped) caps.push('Quantity limited to reported quarterly processing of 348,373 tonnes.');
        if (result.ouncesCapped) caps.push('Additional ounces limited to the 3,465-ounce difference between quarters.');
        if (!result.breakevenFeasible) caps.push(result.breakevenReason);
        el('capacity-note').textContent = caps.join(' ') || 'The plan still needs sufficient suitable ore, hauling capacity, stockpile space and approvals.';
      } catch (error) {
        result = null;
        el('value-error').hidden = false; el('value-error').textContent = error.message;
        el('net-benefit').textContent = 'Unknown';
        el('benefit-summary').textContent = 'A value cannot be calculated until the assumptions are complete and valid.';
        for (const id of ['gross-value', 'royalty-cost', 'haulage-cost', 'preparation-cost', 'software-cost', 'net-value', 'protected-ounces', 'breakeven-tonnes']) el(id).textContent = '—';
        el('capacity-note').textContent = '';
      }
      for (const key of ['downside', 'base', 'upside']) el('case-' + key).setAttribute('aria-pressed', String(selected === key));
      renderFlow();
    }
    function selectPreset(key) {
      if (valueModel) for (const field of fields) el('assume-' + field).value = valueModel.PRESETS[key][field];
      selected = key; calculateValue();
    }
    for (const key of ['downside', 'base', 'upside']) {
      if (valueModel) el('preset-' + key).textContent = currency(valueModel.calculate(valueModel.PRESETS[key]).netContribution);
      el('case-' + key).addEventListener('click', () => selectPreset(key));
    }
    for (const field of fields) el('assume-' + field).addEventListener('input', () => { selected = 'custom'; calculateValue(); });
    el('value-reset').addEventListener('click', () => selectPreset('base'));
    const advanceFlow = () => { flowStep = Math.min(5, flowStep + 1); if (flowStep === 5) haltFlow(); renderFlow(); };
    el('flow-play').addEventListener('click', () => { if (result && !flowTimer && flowStep < 5) { flowTimer = setInterval(advanceFlow, 2500); renderFlow(); } });
    el('flow-pause').addEventListener('click', () => { haltFlow(); renderFlow(); });
    el('flow-next').addEventListener('click', () => { if (result) { haltFlow(); advanceFlow(); } });
    el('flow-reset').addEventListener('click', () => { haltFlow(); flowStep = 0; renderFlow(); });
    window.addEventListener('pagehide', haltFlow);
    selectPreset('base');
  }
  if (el('value-case')) setupValueCase();

  function pause() { clearInterval(timer); timer = null; render(); }
  function render() {
    const values = series();
    const state = stateAt(step, values);
    const regional = mode === 'regional';
    const unavailable = regional && values.length !== 122;
    if (unavailable) state.complete = false;
    const dates = regionalData?.rows || [];
    const dateLabel = index => regional ? dates[index]?.date : `Step ${index + 1}`;
    el('mode-notice').textContent = regional ? 'Historical reconstruction — retrospective regional estimates. These are not mine daily observations. Original availability times are unknown; no historical alert time can be established.' : 'Illustrative walkthrough — every step rainfall value is simulated. Steps are not historical dates.';
    el('regional-details').hidden = !regional;
    el('progress').max = values.length;
    el('step').textContent = regional ? `Regional day ${step} of ${values.length}${step ? ' · ' + dateLabel(step - 1) : ''}` : `Simulated step ${step} of ${values.length}`;
    el('running').textContent = timer ? 'Playing' : step === series().length ? 'Finished' : 'Paused';
    el('progress').value = step;
    const window = values.slice(Math.max(0, step - 3), step);
    el('rain-window').textContent = state.current.total === null ? 'Three complete steps needed' : `${window.join(' + ')} = ${Number(state.current.total.toFixed(2))} mm`;
    el('alert').textContent = state.first ? regional ? `Reconstructed threshold crossing: ${dateLabel(state.first - 1)}. Not a verified historical alert.` : `Illustrative review triggered at step ${state.first}` : regional ? 'No threshold crossing in the available reconstruction so far. Site exposure remains unknown.' : 'No sample trigger yet. Historical exposure remains unknown.';
    el('decision').textContent = state.first ? 'Confirm suitable alternative stockpiles, feed constraints, route access and site approval with the operator. Availability is unknown.' : 'Dependency to review: Fimbiasso ore deliveries supply the Sissingué processing plant.';
    if (unavailable) {
      el('alert').textContent = 'Regional rainfall data unavailable. Historical exposure unknown.';
      el('running').textContent = 'Data unavailable';
      el('rain-window').textContent = 'Unknown';
    }
    el('outcome').hidden = !state.complete;
    el('play').disabled = !!timer || state.complete || unavailable;
    el('next').disabled = state.complete || unavailable;
    el('pause').disabled = !timer;
    const list = el('readings'); list.replaceChildren();
    const start = Math.max(0, step - 14);
    values.slice(start, regional ? Math.min(start + 14, values.length) : values.length).forEach((v, localIndex) => {
      const i = start + localIndex;
      const li = document.createElement('li');
      const label = document.createElement('span'); label.textContent = dateLabel(i);
      const bar = document.createElement('div'); bar.className = 'rain-bar'; bar.style.height = `${(v || 0) * 3 + 4}px`;
      const value = document.createElement('strong'); value.textContent = i < step ? v === null ? 'Unknown' : `${v} mm` : '—';
      if (i >= step) bar.classList.add('unseen');
      li.append(value, bar, label); list.append(li);
    });
  }
  function next() {
    step = Math.min(step + 1, series().length);
    if (step === series().length) { clearInterval(timer); timer = null; }
    render();
  }
  el('play').addEventListener('click', () => { if (!timer && step < series().length) { timer = setInterval(next, 1000); render(); } });
  el('pause').addEventListener('click', pause);
  el('next').addEventListener('click', () => { clearInterval(timer); timer = null; next(); });
  el('reset').addEventListener('click', () => { clearInterval(timer); timer = null; step = 0; render(); });
  el('mode').addEventListener('change', () => { clearInterval(timer); timer = null; step = 0; mode = el('mode').value === 'regional' ? 'regional' : 'illustrative'; render(); });
  window.addEventListener('pagehide', () => clearInterval(timer));
  render();
})();
