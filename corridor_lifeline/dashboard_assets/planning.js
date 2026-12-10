'use strict';
// Scenario editing only. Inventory and financial results are calculated by the API.
(() => {
  const $ = id => document.getElementById(id);
  const node = (tag, text, cls) => { const n = document.createElement(tag); if (text != null) n.textContent = String(text); if (cls) n.className = cls; return n; };
  const number = value => Number.isFinite(value) ? value.toLocaleString('en-AU', {maximumFractionDigits: 2}) : 'Unavailable';
  const money = window.AtlasIQFormat.money;
  const hours = value => value === null ? 'Not reached in horizon' : Number.isFinite(value) ? `${number(value)} h` : 'Unavailable';
  let assessment = null, generation = 0, requesting = false;
  const state = () => window.AtlasIQ.state();
  const changed = () => $('fuel-form').dispatchEvent(new Event('input', {bubbles:true}));

  function inputCell(row, field, value, label, checkbox = false) {
    const cell = node('td'), input = node('input');
    input.type = checkbox ? 'checkbox' : 'number';
    input.dataset.planningField = field; input.setAttribute('aria-label', label);
    if (checkbox) input.checked = value === true;
    else { input.required = true; input.min = '0'; input.step = 'any'; input.value = value; }
    cell.append(input); row.append(cell);
  }
  function renumber(root, kind) {
    [...root.children].forEach((row, index) => {
      row.querySelectorAll('input').forEach(input => input.setAttribute('aria-label', `${kind} ${index+1}: ${input.dataset.planningField.replaceAll('_',' ')}`));
      row.querySelector('button').setAttribute('aria-label', `Remove ${kind.toLowerCase()} ${index+1}`);
    });
  }
  function addRow(kind, values, notify = false) {
    const delivery = kind === 'delivery', root = $(delivery ? 'planning-deliveries' : 'planning-burns');
    if (root.children.length >= 100) { $('planning-status').textContent = 'A maximum of 100 entries is supported per schedule.'; return; }
    const row = node('tr');
    inputCell(row, 'hours', values.hours ?? 0, 'Elapsed scenario hours');
    if (delivery) {
      inputCell(row, 'quantity_l', values.quantity_l ?? 0, 'Quantity / L');
      inputCell(row, 'confirmed', values.confirmed, 'Assumed confirmed for planning', true);
    } else inputCell(row, 'consumption_lph', values.consumption_lph ?? 0, 'Consumption / L per hour');
    const cell = node('td'), remove = node('button', 'Remove', 'quiet compact');
    remove.type = 'button'; remove.dataset.planningRemove = kind;
    remove.addEventListener('click', () => { if (state().busy) return; row.remove(); renumber(root, delivery ? 'Delivery' : 'Consumption change'); changed(); });
    cell.append(remove); row.append(cell); root.append(row);
    renumber(root, delivery ? 'Delivery' : 'Consumption change');
    if (notify) { changed(); row.querySelector('input').focus(); }
  }
  function togglePlan() {
    const enabled = $('planning-enabled').checked;
    $('planning-panel').hidden = !enabled;
    $('planning-panel').disabled = !enabled;
    // Basic arrival fields remain visible as the option fallback and legacy inputs.
    $('planning-status').textContent = enabled ? 'Scheduled arrivals replace the basic delivery. Unconfirmed entries do not replenish inventory. All entries are scenario assumptions.' : 'Basic delivery timing and quantity apply with the constant initial rate. The optional capacity constraint applies in either mode.';
  }
  function populate(inputs, baseline) {
    $('planning-enabled').checked = Object.hasOwn(inputs,'deliveries') || (inputs.burn_schedule || []).length > 0;
    $('planning-capacity').value = inputs.capacity_l ?? '';
    $('planning-horizon').value = inputs.horizon_hours ?? baseline.horizon_hours ?? inputs.delivery_hours;
    $('planning-deliveries').replaceChildren(); $('planning-burns').replaceChildren();
    const arrivals = Object.hasOwn(inputs,'deliveries') ? inputs.deliveries : [{hours:inputs.delivery_hours,quantity_l:inputs.delivery_l,confirmed:true}];
    arrivals.forEach(row => addRow('delivery', row));
    (inputs.burn_schedule || []).forEach(row => addRow('burn', row));
    togglePlan();
  }
  function collect(inputs) {
    const next = {...inputs, horizon_hours:$('planning-horizon').valueAsNumber};
    delete next.capacity_l; delete next.deliveries; delete next.burn_schedule;
    if ($('planning-capacity').value !== '') next.capacity_l = $('planning-capacity').valueAsNumber;
    if ($('planning-enabled').checked) {
      function rows(id) { return [...$(id).children].map(row => Object.fromEntries([...row.querySelectorAll('input')].map(input => [input.dataset.planningField,input.type === 'checkbox' ? input.checked : input.valueAsNumber]))); }
      next.deliveries = rows('planning-deliveries'); next.burn_schedule = rows('planning-burns');
    }
    return next;
  }
  function clearSensitivity() {
    generation++; requesting = false; state().sensitivity = null;
    $('sensitivity-results').replaceChildren(node('p','Run the saved assessment through delivery timing and consumption variations.','empty'));
    $('sensitivity-inspector').replaceChildren(node('p','Select a result to inspect its exact assumptions and calculation.','empty'));
    $('sensitivity-assessment').textContent = assessment ? `Assessment ${assessment.slice(0,12)}` : 'No saved assessment';
    updateSensitivityState();
  }
  function updateSensitivityState() {
    const s = state(); $('sensitivity-run').disabled = !s.assessment || s.dirty || requesting || s.busy;
    if (s.dirty) $('sensitivity-status').textContent = 'Unsaved edits. Save and recalculate before running sensitivity; any displayed result belongs to the previous saved assumptions.';
    else if (requesting) $('sensitivity-status').textContent = 'Calculating scenario variations on the server. No AI or external source call.';
    else if (!s.sensitivity) $('sensitivity-status').textContent = 'Saved assessment only. Deterministic variations are not probabilities or forecast confidence bands.';
    $('sensitivity-results').classList.toggle('stale-result', s.dirty);
  }
  function inspect(cell, result) {
    const root = $('sensitivity-inspector'); root.replaceChildren();
    root.append(node('h3', `Arrival ${cell.arrival_offset_hours >= 0 ? '+' : ''}${number(cell.arrival_offset_hours)} h / consumption ×${number(cell.consumption_multiplier)}`));
    if (cell.status !== 'ok') { root.append(node('p',cell.error || 'Invalid variation. No metric is available.','gap')); return; }
    const m = cell.metrics;
    const list = node('div','','detail-list');
    [['Exposure',money(m.exposure_aud)],['Interruption',hours(m.interruption_hours)],['Reserve threshold',hours(m.hours_to_reserve)],['Physical depletion',hours(m.hours_to_physical_depletion)],['Inventory at horizon',`${number(m.fuel_at_horizon_l)} L`],['Capacity overflow',`${number(m.capacity_overflow_l)} L`],['Horizon',hours(result.horizon_hours)],['Calculation version',result.rule_version],['Source assessment',result.assessment_id]].forEach(([label,value]) => { const row = node('dl','','detail-row'); row.append(node('dt',label),node('dd',value)); list.append(row); });
    const details = node('details'), summary = node('summary','Exact scenario inputs');
    details.append(summary,node('pre',JSON.stringify(cell.inputs,null,2)));
    root.append(list,details,node('p','This variation does not change the saved assessment, its contingency options or the human decision.','subtle'));
  }
  function renderSensitivity(result) {
    const root = $('sensitivity-results'); root.replaceChildren();
    const table = node('table'), caption = node('caption',`Illustrative exposure / AUD. Arrival offsets shift all planned arrivals; consumption multipliers scale every scheduled rate. Fixed horizon ${number(result.horizon_hours)} h.`);
    const head = node('thead'), header = node('tr'), corner = node('th','Arrival shift / consumption'); corner.scope='col'; header.append(corner);
    result.consumption_multipliers.forEach(value => { const th=node('th',`×${number(value)}`); th.scope='col'; header.append(th); });
    head.append(header); const body=node('tbody');
    result.matrix.forEach(group => {
      const row=node('tr'), label=node('th',`${group.arrival_offset_hours >= 0 ? '+' : ''}${number(group.arrival_offset_hours)} h`); label.scope='row'; row.append(label);
      group.cells.forEach(cell => {
        const td=node('td'), button=node('button','','sensitivity-cell'); button.type='button';
        const baseline=cell.arrival_offset_hours===0 && cell.consumption_multiplier===1;
        if (cell.status==='ok') {
          button.append(node('strong',money(cell.metrics.exposure_aud)),node('small',`${number(cell.metrics.interruption_hours)} h interruption${baseline ? ' / baseline' : ''}`));
          button.classList.add(cell.metrics.interruption_hours > 0 ? 'sensitivity-exposed' : 'sensitivity-zero');
        } else { button.append(node('strong','Invalid variation'),node('small','Inspect reason')); }
        if (baseline) button.classList.add('baseline');
        if (cell.status !== 'ok') button.classList.add('invalid');
        button.setAttribute('aria-label',`Arrival shift ${cell.arrival_offset_hours} hours, consumption multiplier ${cell.consumption_multiplier}: ${cell.status==='ok' ? money(cell.metrics.exposure_aud) : 'Invalid variation'}. Inspect assumptions`);
        button.addEventListener('click',()=> { root.querySelectorAll('button').forEach(n=>n.setAttribute('aria-pressed','false')); button.setAttribute('aria-pressed','true'); inspect(cell,result); });
        button.setAttribute('aria-pressed','false'); td.append(button); row.append(td);
      }); body.append(row);
    });
    table.append(caption,head,body); root.append(table);
    const details=node('details'), summary=node('summary','Calculation basis and limitations');
    details.append(summary,node('pre',JSON.stringify({basis:result.basis,limitations:result.limitations,mode:result.mode,as_of:result.as_of},null,2))); root.append(details);
    inspect(result.baseline,result);
    $('sensitivity-status').textContent = `${result.matrix.reduce((n,row)=>n+row.cells.length,0)} variations calculated from saved assessment ${result.assessment_id.slice(0,12)}. Select a cell to inspect. No probability or AI inference.`;
  }
  async function runSensitivity() {
    const s=state(); if (requesting || s.dirty || s.busy || !s.assessment) return;
    const id=s.assessment.assessment_id, token=++generation; requesting=true; updateSensitivityState();
    try {
      const result=await window.AtlasIQ.api('/api/v1/continuity/sensitivity',{assessment_id:id,arrival_offsets_hours:[-12,-6,0,6,12],consumption_multipliers:[0.8,1,1.2]});
      if (generation!==token || state().assessment?.assessment_id!==id || state().dirty) return;
      state().sensitivity=result; renderSensitivity(result);
    } catch(error) {
      if (generation===token) $('sensitivity-status').textContent=`Sensitivity unavailable: ${error.name==='AbortError' ? 'request timed out' : error.message}. Previous results, if shown, retain their original assessment.`;
    } finally { if(generation===token) { requesting=false; $('sensitivity-run').disabled=state().dirty || state().busy || !state().assessment; } }
  }
  $('planning-enabled').addEventListener('change',togglePlan);
  $('planning-add-delivery').addEventListener('click',()=>{if(!state().busy)addRow('delivery',{hours:$('planning-horizon').valueAsNumber,quantity_l:0,confirmed:false},true);});
  $('planning-add-burn').addEventListener('click',()=>{if(!state().busy)addRow('burn',{hours:0,consumption_lph:state().scenario?.inputs.consumption_lph ?? 0},true);});
  $('fuel-form').addEventListener('input',()=>{generation++;requesting=false;updateSensitivityState();});
  $('sensitivity-run').addEventListener('click',runSensitivity);
  window.addEventListener('atlasiq:assessment',()=>{const s=state(); assessment=s.assessment?.assessment_id;populate(s.scenario.inputs,s.assessment.comparison.baseline);clearSensitivity();});
  window.addEventListener('atlasiq:busy',updateSensitivityState);
  window.AtlasIQPlanning={collect};
  if(state().assessment) {assessment=state().assessment.assessment_id;populate(state().scenario.inputs,state().assessment.comparison.baseline);clearSensitivity();}
})();
