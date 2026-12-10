'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('corridor_lifeline/dashboard_assets/mining.js', 'utf8');
const helper = source.slice(source.indexOf('  function renderMonitorStatus(){'), source.indexOf('  function renderWeather(){'));
const refresh = source.split('\n').find(line => line.trim().startsWith('async function refreshMonitor('));
function fixture(view = 'command') {
  const nodes = new Map(), footer = {textContent: 'Monitoring status is loading.'};
  const get = id => {if (!nodes.has(id)) nodes.set(id, {}); return nodes.get(id);};
  let response = {enabled: true, interval_seconds: 900, status: 'ok', last_check_at: 'original-source-time'};
  const calls = {chart: 0, map: 0};
  const context = vm.createContext({S: {view}, $: get, document: {querySelector: () => footer}, human: s => s, stamp: s => s || 'Unknown',
    api: async () => {if (response instanceof Error) throw response; return response;},
    renderWeather: () => calls.chart++, renderMap: () => calls.map++, status: () => {},
    clearTimeout: () => {}, setTimeout: () => 1});
  vm.runInContext(helper + '\n' + refresh, context);
  return {context, get, footer, calls, set: value => {response = value;}, refresh: () => context.refreshMonitor(false)};
}
test('hidden weather view still displays actual enabled monitoring without rebuilding charts', async () => {
  const f = fixture(); await f.refresh();
  assert.match(f.footer.textContent, /monitoring enabled.*15 minute/);
  assert.match(f.footer.textContent, /No verified road status/);
  assert.equal(f.get('monitor-toggle').textContent, 'Pause monitoring');
  assert.equal(f.calls.chart, 0);
});
test('unchanged polls keep lightweight status correct and skip repeated heavy rendering', async () => {
  const f = fixture(); await f.refresh(); const calls = f.calls.map;
  f.footer.textContent = 'obsolete summary'; await f.refresh();
  assert.match(f.footer.textContent, /monitoring enabled/);
  assert.equal(f.calls.map, calls); assert.equal(f.calls.chart, 0);
});
test('paused and stale backend state is displayed without an operational all-clear', async () => {
  const f = fixture(); f.set({enabled: false, status: 'stale'}); await f.refresh();
  assert.equal(f.get('monitor-toggle').textContent, 'Enable monitoring');
  assert.equal(f.get('monitor-state').textContent, 'stale');
  assert.match(f.footer.textContent, /No continuous monitoring enabled/);
});
test('visible weather refresh still rebuilds its chart', async () => {
  const f = fixture('intelligence'); await f.refresh(); assert.equal(f.calls.chart, 1);
});
test('status request failure retains the previously displayed source state', async () => {
  const f = fixture(); await f.refresh(); const retained = f.footer.textContent;
  f.set(new Error('service unavailable')); await f.refresh(); assert.equal(f.footer.textContent, retained);
});
