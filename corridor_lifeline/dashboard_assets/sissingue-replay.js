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
