'use strict';
(() => {
  const PILOT_STORAGE = 'atlasiq.pilotMode';
  const detectPilotMode = () => {
    let search = null, hashQuery = null, serverPilot = false;
    try {
      search = new URLSearchParams(location.search);
      hashQuery = new URLSearchParams(location.hash.split('?')[1] || '');
      const meta = document.querySelector('meta[name="atlasiq-pilot-mode"]');
      serverPilot = !!(meta && /^(on|1|true)$/i.test((meta.content || '').trim()));
    } catch { /* URL/meta parsing failed: fall back to tab storage only. */ }
    const off = !!((search && search.get('pilot') === '0') || (hashQuery && hashQuery.get('pilot') === '0'));
    const forced = !!((search && search.get('pilot') === '1') || (hashQuery && hashQuery.get('pilot') === '1'));
    if (off) { try { sessionStorage.removeItem(PILOT_STORAGE); } catch { /* explicit exit still wins */ } return false; }
    if (forced) { try { sessionStorage.setItem(PILOT_STORAGE, '1'); } catch { /* explicit activation still works without storage */ } return true; }
    if (serverPilot) return true;
    try { return sessionStorage.getItem(PILOT_STORAGE) === '1'; } catch { return false; }
  };
  const PILOT = detectPilotMode();
  window.AtlasIQPilotMode = PILOT;
  if (PILOT) document.documentElement.classList.add('pilot-mode');
  const $ = id => document.getElementById(id);
  const el = (tag, value = '', cls = '') => { const n = document.createElement(tag); if (value !== undefined && value !== null) n.textContent = String(value); if (cls) n.className = cls; return n; };
  const fmt = value => Number.isFinite(value) ? value.toLocaleString('en-AU', {maximumFractionDigits: 2}) : 'Unavailable';
  const hours = value => value === null ? 'Not reached in horizon' : `${fmt(value)} h`;
  const money = window.AtlasIQFormat.money;
  const human = value => ({requires_human_verification:'Human verification required',not_requested:'Not requested',unconfigured:'Not configured',not_connected:'Not connected',not_configured:'Not configured',completed:'Complete',error:'Error',failed:'Failed',unavailable:'Unavailable',not_checked:'Not checked',synthetic_unverified:'Synthetic / unverified',current:'Current',stale:'Stale',invalid:'Invalid',ok:'Available',partial:'Partial',queued:'Queued',running:'Running',blocked:'Waiting for configuration',interrupted:'Interrupted',approved:'Approved for planning',rejected:'Rejected'})[value] || (typeof value === 'string' ? value.replaceAll('_',' ') : 'Unavailable');
  const stamp = value => { if (!value) return 'Not recorded'; const d = new Date(value); return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString('en-AU',{timeZone:'Australia/Perth',day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',hour12:false})+' AWST'; };
  const safeURL = value => { try { const u = new URL(value); return ['https:','http:'].includes(u.protocol) && !u.username && !u.password ? u.href : null; } catch { return null; } };
  const fields = [['fuel_l','Diesel inventory / L'],['consumption_lph','Consumption / L per hour'],['reserve_l','Minimum reserve / L'],['delivery_hours','Delivery ETA / hours'],['delivery_l','Delivery quantity / L'],['downtime_cost_audph','Downtime loss / AUD per hour']];
  const views = {command:['Map','Explore events, sources and operational connections.'],intelligence:['Global intelligence','Source evidence, model forecasts and visible data quality.'],operations:['Operations','Sites, suppliers, resources and their critical dependencies.'],continuity:['Continuity engine','Inventory runway and financial exposure under explicit assumptions.'],investigations:['Investigations','Real source checks and analytical tools, with optional AI reasoning.'],resolve:['Resolve','Compare contingencies and retain the human decision.'],executive:['Executive briefing','An assessment, its evidence and the decision behind it.'],agents:['Agent activity','Actual investigation jobs, tool invocations and execution history.']};
  const assets = []; // Populated from the persisted operational network.
  const S = {geospatial:null,assessment:null,scenario:null,evidence:[],gaps:[],jobs:[],job:null,monitor:null,history:{assessments:[],approvals:[],investigations:[]},network:null,selectedAsset:'mine',scope:'global',view:'command',busy:false,dirty:false,selectedOption:null,weatherSite:0,weatherHour:0,weatherField:'rain_mm',queue:'all',poll:null,pollGeneration:0,monitorTimer:null,weatherSignature:null,briefText:'',pilotScenarioNote:'',pilotPrincipal:null,pilotSites:[],pilotSiteId:null,pilotRunway:null,pilotReadings:[],pilotAudit:null,pilotScrollTarget:null};
  let camera = {x:0,y:0,w:1000,h:500}, drag = null;
  function status(message, error=false){$('status').textContent=message;$('status').classList.toggle('error',error);}
  async function api(path, body){const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),90000);try{const response=await fetch(path,{method:body===undefined?'GET':'POST',credentials:'same-origin',headers:body===undefined?{}:{'Content-Type':'application/json','X-AtlasIQ-Token':document.querySelector('meta[name="atlasiq-token"]').content},body:body===undefined?undefined:JSON.stringify(body),signal:controller.signal});const data=await response.json().catch(()=>({}));if(response.status===401){$('login-panel').hidden=false;$('access-token').focus();throw new Error('Sign in with your workspace access token to continue.');}if(!response.ok)throw new Error(typeof data.error==='string'?data.error:typeof data.detail==='string'?data.detail:Array.isArray(data.detail)?data.detail.map(item=>`${(item.loc||[]).join('.')}: ${item.msg}`).join('; '):`Request failed (${response.status}).`);return data;}finally{clearTimeout(timeout);}}
  async function action(button,job){if(S.busy)return;S.busy=true;window.dispatchEvent(new CustomEvent('atlasiq:busy'));const controls=[...document.querySelectorAll('input,select,textarea')].map(n=>[n,n.disabled]);controls.forEach(([n])=>n.disabled=true);if(button)button.disabled=true;try{await job();}catch(e){status(e.name==='AbortError'?'Request timed out. Retry when the service is available.':e.message,true);}finally{S.busy=false;controls.forEach(([n,disabled])=>{if(n.isConnected)n.disabled=disabled;});if(button)button.disabled=false;window.dispatchEvent(new CustomEvent('atlasiq:busy'));}}
  function badge(value){return el('span',human(value),'state '+(value||''));}
  function addDetail(target,rows){const root=typeof target==='string'?$(target):target;root.replaceChildren();rows.forEach(([key,value])=>{const row=el('dl','','detail-row');row.append(el('dt',key),el('dd',value));root.append(row);});}
  function navigate(view,write=true){if(PILOT&&view!=='continuity')view='continuity';if(!views[view])view='command';if(['operations','continuity','resolve','executive'].includes(view)&&S.scope!=='mine')setScope('mine');S.view=view;if(write)window.scrollTo(0,0);Object.keys(views).forEach(key=>{const active=key===view;$(`view-${key}`).hidden=!active;});document.querySelectorAll('[data-view]').forEach(n=>{if(n.dataset.view===view&&n.closest('.secondary-navigation'))n.closest('.secondary-navigation').open=true;n.classList.toggle('active',n.dataset.view===view);if(n.dataset.view===view)n.setAttribute('aria-current','page');else n.removeAttribute('aria-current');});$('breadcrumb').textContent=views[view][0];$('page-title').textContent=views[view][0];$('page-subtitle').textContent=views[view][1];if(write&&location.hash!==routeURL(view))history.pushState(null,'',routeURL(view));if(view==='agents'){refreshJobs(false);refreshHistory(false);}if(view==='executive')renderBrief();if(PILOT&&['resolve','executive'].includes(view))refreshHistory(false);if(view==='intelligence'&&!PILOT)renderWeather();if(PILOT){renderPilotHero();renderPilotWorkspace();}publish();window.dispatchEvent(new CustomEvent('atlasiq:route'));}
  function setScope(scope,fit=true){if(PILOT)scope='mine';S.scope=scope==='mine'?'mine':'global';$('scope-select').value=S.scope;document.body.classList.toggle('scope-global',S.scope==='global');$('scope-description').textContent=PILOT?'Pilot workspace · Tenant-scoped readings · Prototype':(S.scope==='global'?'Global external intelligence · No customer operation selected':'Fictional West African mine · Synthetic operating inputs');const strip=document.querySelector('.scope-strip');strip.querySelector('strong').textContent=S.scope==='global'?'Global intelligence / mining demo available':'Synthetic mining demonstration';strip.querySelector('span:last-child').textContent=S.scope==='global'?'External reports are source context. Select the fictional mine to inspect supply continuity.':'Mine, inventory, suppliers and disruption are synthetic. External reports keep their original provenance.';document.querySelector('.map-top-label div').replaceChildren(el('span',S.scope==='global'?'Global operations':'West African supply network'),el('small',S.scope==='global'?'External context / synthetic assets marked':'Illustrative locations / schematic route'));document.querySelector('.incident-panel h2').textContent=S.scope==='global'?'Intelligence queue':'Incident queue';$('queue-all').textContent=S.scope==='global'?'All records':'All incidents';document.querySelector('.map-panel .panel-meta').textContent=S.scope==='global'?'Global external-source context':'West African supply network';if(fit){camera=S.scope==='global'?{x:0,y:0,w:1000,h:500}:{x:471,y:221,w:31,h:22};drawCamera();}renderQueue();selectAsset(S.selectedAsset,false,false);renderMap();if(S.scope==='global'&&['operations','continuity','resolve','executive'].includes(S.view))navigate('command');}
  function comparison(){return S.assessment?.comparison||{};}
  function baseline(){return comparison().baseline||{};}
  function selectedDecision(){return S.history.approvals.find(row=>row.assessment_id===S.assessment?.assessment_id)||S.assessment?.approval||null;}
  function populateInputs(){
    if(!S.scenario)return;
    $('preserve-reserve').checked=!!S.scenario.inputs.preserve_reserve;
    $('input-fields').replaceChildren();
    fields.forEach(([key,label])=>{const wrap=el('label',label),input=el('input');input.type='number';input.name=key;input.id=`input-${key}`;input.required=true;input.min='0';input.step='any';input.value=S.scenario.inputs[key]??'';wrap.append(input);$('input-fields').append(wrap);});
    $('option-fields').replaceChildren();
    (S.scenario.options||[]).forEach((option,index)=>{
      const section=el('div','','option-edit');section.append(el('h3',option.name));
      const grid=el('div','','fields'), overrides=option.overrides||{};
      const addNumber=(key,label,value,group)=>{const wrap=el('label',label),input=el('input');input.type='number';input.min='0';input.step='any';input.required=true;input.value=value;input.dataset.option=String(index);input.dataset.key=key;if(group)input.dataset.overrideGroup=group;wrap.append(input);grid.append(wrap);};
      addNumber('cost_aud','Option cost / AUD',option.cost_aud);
      const groups=[['arrival','Replace arrivals with one assumed confirmed delivery',['delivery_hours','delivery_l'].some(key=>Object.hasOwn(overrides,key))&&!Object.hasOwn(overrides,'deliveries')],['burn','Replace consumption schedule with a constant rate',Object.hasOwn(overrides,'consumption_lph')&&!Object.hasOwn(overrides,'burn_schedule')]];
      groups.forEach(([group,label,checked])=>{const wrap=el('label',label,'reserve-policy'),toggle=el('input');toggle.type='checkbox';toggle.checked=checked;toggle.dataset.optionToggle=String(index);toggle.dataset.overrideGroup=group;wrap.prepend(toggle);section.append(wrap);toggle.addEventListener('change',()=>section.querySelectorAll(`input[data-option="${index}"][data-override-group="${group}"]`).forEach(input=>input.disabled=!toggle.checked));});
      addNumber('delivery_hours','Option delivery / elapsed hours',overrides.delivery_hours??S.scenario.inputs.delivery_hours,'arrival');
      addNumber('delivery_l','Option delivery quantity / L',overrides.delivery_l??S.scenario.inputs.delivery_l,'arrival');
      addNumber('consumption_lph','Option constant consumption / L per hour',overrides.consumption_lph??S.scenario.inputs.consumption_lph,'burn');
      section.append(grid);
      if(Object.hasOwn(overrides,'deliveries')||Object.hasOwn(overrides,'burn_schedule'))section.append(el('p','This option contains an explicit schedule in its saved record. Unticked replacement controls preserve that schedule.','subtle'));
      groups.forEach(([group,,checked])=>section.querySelectorAll(`input[data-option="${index}"][data-override-group="${group}"]`).forEach(input=>input.disabled=!checked));
      $('option-fields').append(section);
    });
  }
  function renderAssessment(data){S.assessment=data;S.scenario=data.scenario||S.scenario;S.sensitivity=null;S.dirty=false;S.selectedOption=null;$('input-state').textContent='Calculated';$('approval-form').hidden=true;$('approval-empty').hidden=false;$('approval-status').textContent='';populateInputs();const b=baseline(),options=comparison().options||[];$('metric-runway').textContent=hours(b.hours_to_reserve);$('metric-delivery').textContent=hours(b.delivery_hours);$('metric-interruption').textContent=hours(b.interruption_hours);$('metric-exposure').textContent=money(b.exposure_aud);const headline=options.find(o=>o.id===data.comparison?.headline_option_id)||options.find(o=>o.cost_coverage==='complete_within_stated_model');$('metric-benefit').textContent=headline?money(headline.net_benefit_aud):'Incomplete cost basis';$('assessment-stamp').textContent=stamp(data.as_of);$('ai-connection').textContent=data.ai?.configured?'AI configured / on request':'AI not configured';$('ai-connection').classList.toggle('connected',!!data.ai?.configured);$('ai-explanation').textContent=data.ai?.configured?`${data.ai.model||'Configured model'} configured. Manual AI investigations incur API charges separately from the automatic live-feed cap. Tools remain deterministic.`:'No model key configured. Real analytical tools run; AI reasoning waits for server configuration.';S.evidence=data.evidence||[];S.gaps=data.gaps||[];renderEvidence();renderQueue();renderOptions();renderOperations();renderExposure();renderContinuity();renderDecision();renderBrief();renderMap();$('investigation-result').replaceChildren(emptyInvestigation());$('investigation-state').textContent='Not started';renderPilotHero();window.dispatchEvent(new CustomEvent('atlasiq:assessment'));publish();}
  function emptyInvestigation(){const div=el('div','','empty-large');div.append(el('h3','Launch a traceable investigation'),el('p','Execute source checks, continuity calculations and option comparison for this assessment. The timeline shows actual work; AI reasoning runs only when requested and configured.'));return div;}
  function renderQueue(){const queue=$('incident-queue');queue.replaceChildren();const showContext=S.scope==='global'||S.queue==='evidence';if(showContext){const mapped=(S.geospatial?.features||[]).filter(f=>f.properties?.layer==='events').map(f=>({...f.properties,id:f.properties.id||f.id,title:f.properties.name,lat:f.geometry.coordinates[1],lon:f.geometry.coordinates[0],_mapFeature:f}));const records=[...new Map([...S.evidence.filter(item=>Number.isFinite(item.lat)&&Number.isFinite(item.lon)),...mapped].map(item=>[item.id,item])).values()];$('incident-count').textContent=String(records.length+(S.assessment&&S.queue!=='evidence'?1:0));if(!records.length){const empty=el('div','','context-mini');const catalogue=S.geospatial?.layers?.find(layer=>layer.id==='events');empty.append(el('strong',catalogue?.available?'No earthquake reports in this map viewport':'No global source check loaded'),el('p',catalogue?.available?`${catalogue.total_count} reports cached across the global catalogue. Pan or choose World to inspect them; absence here does not establish safety.`:'Use Layers & sources to refresh public feeds. A missing feed is not an all-clear.'));queue.append(empty);}records.slice(0,5).forEach(item=>{const div=el('div','','context-mini');div.append(el('strong',item.title),el('p',stamp(item.observed_at)));const button=el('button','Inspect source','text-action');button.addEventListener('click',()=>{if(item._mapFeature){window.dispatchEvent(new CustomEvent('atlasiq:map-feature-select',{detail:{feature:item._mapFeature}}));$('map-selected-feature')?.scrollIntoView({block:'nearest'});}else{navigate('intelligence');document.getElementById(`source-${String(item.id).replace(/[^a-z0-9]/gi,'')}`)?.scrollIntoView({block:'center'});}});div.append(button);queue.append(div);});}else $('incident-count').textContent=S.assessment?'1':'0';if(S.assessment&&S.queue!=='evidence'){const button=el('button','','incident-card'+(S.scope==='mine'?' selected':''));const top=el('div','','incident-top');top.append(el('span','Fuel continuity'),el('span','Synthetic'));button.append(top,el('strong','Diesel supply delay'),el('p',S.assessment.incident?.summary||'Illustrative delivery delay on a mine supply corridor.'));const bottom=el('div','','incident-bottom');bottom.append(el('span',S.scope==='global'?'Open mining demonstration':hours(baseline().hours_to_reserve)+' runway'),el('span',S.scope==='mine'?money(baseline().exposure_aud):'Synthetic example'));button.append(bottom);button.addEventListener('click',()=>{setScope('mine');selectAsset('mine');status('Synthetic mine incident selected. Launch an investigation to run analytical tools.');});queue.append(button);} $('queue-all').classList.toggle('selected',S.queue==='all');$('queue-evidence').classList.toggle('selected',S.queue==='evidence');}
  function renderEvidence(){const root=$('evidence-register');root.replaceChildren();$('evidence-count').textContent=String(S.evidence.length);if(!S.evidence.length)root.append(el('p','No external evidence loaded. Refresh source context or launch a job with source refresh.','empty'));S.evidence.forEach(item=>{const article=el('article','','evidence-record');article.id=`source-${String(item.id||item.title).replace(/[^a-z0-9]/gi,'')}`;const heading=el('h3',item.title||'Source record');heading.append(badge(item.health||'not_checked'));article.append(heading);const url=safeURL(item.url);if(url){const a=el('a',url);a.href=url;a.target='_blank';a.rel='noopener noreferrer';article.append(a);}article.append(el('p',item.summary||'No source summary supplied.'));const meta=el('div','','evidence-meta');meta.append(el('span',`Observed ${stamp(item.observed_at)}`),el('span',`Retrieved ${stamp(item.retrieved_at)}`));article.append(meta);if(item.error)article.append(el('p',item.error));root.append(article);});$('coverage-gaps').replaceChildren();const gaps=S.gaps.length?S.gaps:['No source-to-mine impact has been verified. Model forecasts and catalogue events do not establish a closure.'];gaps.forEach(gap=>$('coverage-gaps').append(el('p',gap,'gap')));renderQueue();renderMap();}
  function renderExposure(){const root=$('exposure-rows');root.replaceChildren();if(!S.assessment)return;const tr=el('tr'),name=el('td');name.append(el('strong',S.assessment.mining_context?.site||assets[0]?.name||'Demonstration mine'),el('small','Diesel / synthetic operation'));const incident=el('td');incident.append(el('span','Supply delay'),el('small','Unverified scenario'));const decision=el('td');decision.append(el('span',selectedDecision()?human(selectedDecision().decision):'Awaiting human review','state'));const button=el('button','Open','text-action');button.addEventListener('click',()=>{setScope('mine');navigate('resolve');});decision.append(button);tr.append(name,incident,el('td',hours(baseline().hours_to_reserve),'amber'),el('td',hours(baseline().delivery_hours)),el('td',money(baseline().exposure_aud),'amber'),decision);root.append(tr);}
  function renderOperations(){const root=$('asset-register');root.replaceChildren();assets.forEach(asset=>{const tr=el('tr'),name=el('td');name.append(el('strong',asset.name),el('small',asset.id));const select=el('button','Inspect','quiet');select.addEventListener('click',()=>selectAsset(asset.id));const td=el('td');td.append(select);tr.append(name,el('td',asset.type),el('td',asset.role),el('td',`${fmt(asset.lat)}°, ${fmt(asset.lon)}°`),el('td','Synthetic / unverified'),td);root.append(tr);});const context=S.assessment?.mining_context||{};addDetail('dependency-detail',[['Site',context.site||assets[0]?.name||'Demonstration mine'],['Critical resource','Diesel'],['Production dependency','Fuel exhaustion halts production / scenario assumption'],['Supplier relationship','Synthetic / no commercial relationship'],['Supply route','Illustrative polyline / no road clearance'],['Domain records',S.network?'Persistent network records loaded':'Local scenario network']]);selectAsset(S.selectedAsset,false,false);}
  function selectAsset(id,updateMap=true,writeURL=true){const asset=assets.find(a=>a.id===id||a.record_id===id)||assets[0];if(!asset){$('asset-detail').replaceChildren(el('p','No operational assets returned by the backend.','empty'));return;}S.selectedAsset=asset.id;if(writeURL)S.selectedEntity=asset.record_id;if(writeURL&&window.AtlasIQ)history.replaceState(null,'',routeURL());addDetail('asset-detail',[['Asset',asset.name],['Type',asset.type],['Role',asset.role],['Latitude / longitude',`${asset.lat}, ${asset.lon}`],['Record ID',asset.record_id],['Source',asset.source||'Source unavailable'],['Verification','No real facility or supplier commitment established']]);const inspector=$('map-inspector');inspector.replaceChildren();if(S.scope==='global'){inspector.append(el('div','Global external context / no customer operation selected'),el('small','Operational asset locations are explicitly fictional. Select a map asset to open the mining demonstration.'));if(updateMap)renderMap();publish();return;}const summary=el('div');summary.append(el('strong',asset.name),el('p',`${asset.type} · ${asset.role} · Synthetic`));const button=el('button','Inspect dependency','quiet');button.addEventListener('click',()=>navigate('operations'));inspector.append(summary,button);if(updateMap)renderMap();publish();}
  function renderOptions(){const root=$('options');root.replaceChildren();$('comparison-horizon').textContent=`Shared horizon ${hours(baseline().horizon_hours)}`;(comparison().options||[]).forEach(option=>{const tr=el('tr'),name=el('td');name.append(el('strong',option.name),el('small',option.cost_coverage==='partial'?`Partial cost model: ${(option.excluded_costs||[]).join(', ')}`:'Feasibility unverified / no action executed'));(option.override_effects||[]).forEach(effect=>name.append(el('small',effect)));const td=el('td'),button=el('button','Review','secondary');button.addEventListener('click',()=>{if(S.busy)return;if(S.dirty){status('Recalculate edited assumptions before reviewing an option.',true);navigate('continuity');return;}S.selectedOption=option.id;$('approval-form').hidden=false;$('approval-empty').hidden=true;$('approval-title').textContent=option.name;$('approval-status').textContent='';$('reviewer').focus();});td.append(button);tr.append(name,el('td',hours(option.continuity?.interruption_hours)),el('td',money(option.continuity?.exposure_aud)),el('td',money(option.cost_aud)),el('td',money(option.net_benefit_aud),'cyan'),td);root.append(tr);});}
  function renderContinuity(){const b=baseline();$('runway-summary').replaceChildren();[['Physical depletion',hours(b.hours_to_physical_depletion)],['Reserve threshold',hours(b.hours_to_reserve)],['Modelled interruption',hours(b.interruption_hours)]].forEach(([label,value])=>{const div=el('div');div.append(el('span',label),el('strong',value));$('runway-summary').append(div);});addDetail('continuity-detail',[['Usable inventory',`${fmt(b.usable_fuel_l)} L`],['Minimum reserve',`${fmt(S.scenario?.inputs.reserve_l)} L`],['Supply arrival',hours(b.delivery_hours)],['Assessment horizon',hours(b.horizon_hours)],['Capacity limit',Number.isFinite(S.scenario?.inputs.capacity_l)?`${fmt(S.scenario.inputs.capacity_l)} L`:'Not specified'],['Inventory at horizon',`${fmt(b.fuel_at_horizon_l)} L`],['Capacity overflow excluded',`${fmt(b.capacity_overflow_l)} L`],['Unconfirmed arrivals ignored',fmt(b.ignored_unconfirmed_deliveries)],['Downtime loss assumption',`${money(S.scenario?.inputs.downtime_cost_audph)} / hour`],['Illustrative exposure',money(b.exposure_aud)]]);$('assumptions').replaceChildren(...(b.assumptions||[]).map(v=>el('li',v)));$('calculation-record').textContent=JSON.stringify({assessment_id:S.assessment?.assessment_id,as_of:S.assessment?.as_of,inputs:S.scenario?.inputs,baseline:b},null,2);drawRunway();renderLedger(b);}
  function renderLedger(b){const root=$('inventory-ledger');if(!root)return;root.replaceChildren();const table=el('table'),head=el('thead'),header=el('tr');['Elapsed / h','Inventory / L','Consumption / L/h','Received / L','Overflow / L','Event'].forEach(label=>{const th=el('th',label);th.scope='col';header.append(th);});head.append(header);const body=el('tbody');(b.inventory_trace||[]).forEach(point=>{const row=el('tr');[fmt(point.hours),fmt(point.fuel_l),fmt(point.consumption_lph),Number.isFinite(point.received_l)?fmt(point.received_l):'—',Number.isFinite(point.capacity_overflow_l)?fmt(point.capacity_overflow_l):'—',point.event?human(point.event):Number.isFinite(point.received_l)?'Boundary / arrival':`Interval end / ${fmt(point.interruption_hours)} h interruption`].forEach(value=>row.append(el('td',value)));body.append(row);});table.append(head,body);root.append(table);}
  const svgNode=(tag,attrs={},value)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,String(v)));if(value!==undefined)n.textContent=String(value);return n;};
  function drawRunway(){const svg=$('runway');svg.replaceChildren();if(!S.scenario)return;const input=S.scenario.inputs,b=baseline(),horizon=Math.max(b.horizon_hours||input.delivery_hours,1),maxFuel=Math.max(input.fuel_l,input.delivery_l,input.reserve_l,1,...(b.inventory_trace||[]).map(point=>point.fuel_l).filter(Number.isFinite))*1.13;const x=t=>45+t/horizon*650,y=v=>216-Math.min(Math.max(v,0),maxFuel)/maxFuel*180;for(let i=0;i<=4;i++){const h=horizon*i/4;svg.append(svgNode('line',{x1:x(h),x2:x(h),y1:25,y2:216,stroke:'#263d4b','stroke-width':1}),svgNode('text',{x:x(h),y:238,fill:'#7694a7','font-size':9,'text-anchor':'middle'},`${fmt(h)}h`));}const reserve=y(input.reserve_l);svg.append(svgNode('line',{x1:45,x2:695,y1:reserve,y2:reserve,stroke:'#a48755','stroke-dasharray':'5 4'}),svgNode('text',{x:47,y:reserve-7,fill:'#bca06e','font-size':9},`Reserve ${fmt(input.reserve_l)} L`));let points=[];if(Array.isArray(b.inventory_trace)&&b.inventory_trace.length){points=b.inventory_trace.map(p=>[p.hours,p.fuel_l]).filter(p=>p.every(Number.isFinite));}if(!points.length){const depletion=input.consumption_lph>0?input.fuel_l/input.consumption_lph:Infinity;const eta=input.delivery_hours;points=[[0,input.fuel_l],[Math.min(depletion,eta,horizon),Math.max(0,input.fuel_l-Math.min(depletion,eta,horizon)*input.consumption_lph)]];if(eta<=horizon){const before=Math.max(0,input.fuel_l-eta*input.consumption_lph);points.push([eta,before],[eta,before+input.delivery_l],[horizon,Math.max(0,before+input.delivery_l-(horizon-eta)*input.consumption_lph)]);}else points.push([horizon,Math.max(0,input.fuel_l-horizon*input.consumption_lph)]);}const path=points.map((p,i)=>`${i?'L':'M'}${x(p[0])},${y(p[1])}`).join(' ');svg.append(svgNode('path',{d:path,fill:'none',stroke:'#75d8d4','stroke-width':2.5}));points.forEach(p=>svg.append(svgNode('circle',{cx:x(p[0]),cy:y(p[1]),r:3,fill:'#a4e6df'})));svg.append(svgNode('text',{x:45,y:13,fill:'#8eb1c2','font-size':9},'Fuel inventory / L'),svgNode('text',{x:692,y:255,fill:'#708fa3','font-size':9,'text-anchor':'end'},'Elapsed scenario time / hours'));}
  function renderDecision(){const decision=selectedDecision(),root=$('decision-record');root.replaceChildren();if(!decision){root.append(el('p','No human decision recorded for this assessment.','empty'));return;}root.append(el('h3',human(decision.decision)));addDetail(root,[['Option',decision.option_id],['Reviewer',decision.reviewer],['Recorded',stamp(decision.recorded_at||decision.approved_at)],['Reason',decision.reason],['Execution','No external action executed']]);}
  function renderBrief(){const b=baseline(),decision=selectedDecision(),best=(comparison().options||[]).find(o=>o.id===(decision?.option_id||comparison().headline_option_id))||(comparison().options||[]).find(o=>o.cost_coverage==='complete_within_stated_model'),job=S.job?.assessment_id===S.assessment?.assessment_id?S.job:null,result=job?.result;const root=$('executive-brief');root.replaceChildren();if(!S.assessment)return;const sections=[['Operational situation',`${S.assessment.title||'Mine continuity assessment'}. ${S.assessment.incident?.summary||''} Operating data and disruption are synthetic; no current road closure or supplier commitment is verified.`],['Resource & financial exposure',`${fmt(S.scenario?.inputs.fuel_l)} L diesel inventory, ${fmt(S.scenario?.inputs.consumption_lph)} L/hour initial consumption${S.scenario?.inputs.burn_schedule?.length?`, followed by ${S.scenario.inputs.burn_schedule.length} scheduled rate change(s)`:''}, and ${fmt(S.scenario?.inputs.reserve_l)} L minimum reserve. Reserve threshold: ${hours(b.hours_to_reserve)}. Expected delivery: ${hours(b.delivery_hours)}. Modelled interruption: ${hours(b.interruption_hours)}. Inventory at horizon ${fmt(b.fuel_at_horizon_l)} L; capacity overflow excluded ${fmt(b.capacity_overflow_l)} L; unconfirmed arrivals ignored ${fmt(b.ignored_unconfirmed_deliveries)}. Illustrative downtime exposure: ${money(b.exposure_aud)}, using ${money(S.scenario?.inputs.downtime_cost_audph)} per hour.`],['Contingency comparison',best?`${best.name}: ${best.override_effects?.length?best.override_effects.join(' ')+' ':''}Option cost ${money(best.cost_aud)}, residual downtime exposure ${money(best.continuity?.exposure_aud)}, and potential net cost avoidance ${money(best.net_benefit_aud)}. Availability, transport feasibility and production consequences require verification. ${best.cost_coverage!=='complete_within_stated_model'?`Partial or unspecified cost model. Excluded costs: ${(best.excluded_costs||[]).join('; ')||'Cost coverage unspecified'}. The net figure cannot be treated as a complete economic benefit.`:'Complete only within the stated model; operational feasibility remains unverified.'}`:'No contingency options evaluated.'],['Evidence & investigation',job?`Job ${job.id||job.job_id}: ${human(job.status)}. ${S.evidence.length} external-event records; ${result?.investigation?.weather_context?.weather?.sites?.length??0} cached forecast points inspected. No fresh source check is implied. AI reasoning: ${human(result?.ai?.status||'not_requested')}. Source context does not establish mine impact.`:'No investigation job linked to this assessment. Run analytical tools and source checks before operational use.'],['Human decision',decision?`${human(decision.decision)} by ${decision.reviewer}. Option: ${decision.option_id}. Reason: ${decision.reason}. No external action executed.`:'Pending human review. No external action executed.']];if(!S.dirty&&S.sensitivity?.assessment_id===S.assessment.assessment_id)sections.push(["Deterministic sensitivity",`Saved assessment ${S.sensitivity.assessment_id}. ${S.sensitivity.valid_cells} valid variations and ${S.sensitivity.invalid_cells} invalid variations; arrival shifts ${S.sensitivity.arrival_offsets_hours.join(", ")} hours, consumption multipliers ${S.sensitivity.consumption_multipliers.join(", ")}, fixed ${fmt(S.sensitivity.horizon_hours)} hour horizon. These are assumption variations, not probabilities; no AI or provider request was made. Full cell inputs and provenance are included in the assessment JSON export.`]);if(result?.ai?.narrative)sections.push(['AI-assisted findings / review required',result.ai.narrative]);const gaps=S.gaps.length?S.gaps:['The disruption and operating inputs are synthetic and unverified.'];sections.push(['Evidence gaps & boundaries',gaps.join('\n')]);sections.forEach(([title,value])=>root.append(el('h3',title),el('p',value,'ai-narrative')));$('brief-date').textContent=`Assessment ${stamp(S.assessment.as_of)}`;const external=S.externalBrief,record=external?.latest_successful_run;
    const supplement=record?[['Separate external intelligence context',`Recorded AI interpretation ${stamp(record.finished_at)}. Run ${record.id}. ${record.narrative||record.artifact?.summary||'No narrative'}. No verified connection to the synthetic financial scenario.`],['External source provenance',(external.sources||[]).map(source=>`${source.id}: ${source.url||'URL unavailable'}; retrieved ${stamp(source.retrieved_at)}; observed ${stamp(source.observed_at)}; forecast valid ${stamp(source.forecast_valid_at)} to ${stamp(source.forecast_valid_until)}; recorded health ${human(source.health)}.`).join('\n')],['Current cached feed state',`${human(external.current_freshness?.weather?.status)} as checked ${stamp(external.as_of)}. This does not revalidate the historical AI findings.`]]:[];
    S.briefText=['AtlasIQ / Mine continuity briefing',stamp(S.assessment.as_of),'Synthetic demonstration / deterministic calculation',...[...sections,...supplement].flatMap(([title,value])=>['',title,value])].join('\n');}
  const actorName=value=>({orchestrator:'Workflow coordinator',source_connector:'Source connector',deterministic_tool:'Analytical tool',ai_model:'AI model'})[value]||human(value);
  function renderEvents(target,events,compact=false){const root=$(target);root.replaceChildren();if(!events?.length){root.append(el('p','No executed tool events for this run.','empty'));return;}(compact?events.slice(-4):events).forEach(event=>{const item=el('article','','event '+(event.status||'')),meta=el('div','','event-meta');meta.append(el('span',actorName(event.actor)),el('span',human(event.status)));item.append(el('h3',human(event.tool||event.stage)),meta,el('p',event.message||''),el('small',stamp(event.at)));if(event.output&&!compact){const detail=el('details'),summary=el('summary','Tool output');detail.append(summary,el('pre',JSON.stringify(event.output,null,2)));item.append(detail);}root.append(item);});}
  function renderJob(job){S.job=job;const id=job.id||job.job_id;$('job-state').textContent=human(job.status);$('job-state').className='state '+job.status;$('activity-title').textContent=['running','queued'].includes(job.status)?'Investigation in progress':job.status==='completed'?'Investigation complete':'Investigation record';$('activity-description').textContent=`${job.events?.length||0} recorded events · ${job.use_ai?'AI reasoning requested':'Deterministic tools requested'}. ${job.refresh_sources?'External refresh requested.':'Using available source records.'}`;$('selected-job').textContent=id;renderEvents('activity-events',job.events,true);renderEvents('agent-events',job.events);renderEvents('investigation-events',job.events);const same=job.assessment_id===S.assessment?.assessment_id;$('investigation-state').textContent=human(job.status);if(!same){$('investigation-result').replaceChildren(el('p','This job belongs to a different saved assessment. Load its assessment from Agent activity to see matching continuity results.','gap'));return;}if(job.result){const result=job.result,review=result.investigation||{},root=$('investigation-result');S.evidence=result.evidence||review.evidence||S.evidence;S.gaps=review.gaps||S.gaps;renderEvidence();root.replaceChildren(el('h3','Assessment findings'));root.append(el('p',`${human(review.incident_verification||'requires_human_verification')}. The tools calculated exposure for the supplied assumptions; they do not establish a real supply interruption.`));if(review.comparison){root.append(el('h3','Deterministic continuity tools'),el('p',`Modelled interruption ${hours(review.comparison.baseline?.interruption_hours)} and downtime exposure ${money(review.comparison.baseline?.exposure_aud)}. ${review.comparison.options?.length||0} contingency options compared.`));}root.append(el('h3','AI reasoning'),el('p',human(result.ai?.status||'not_requested')));if(result.ai?.narrative)root.append(el('p',result.ai.narrative,'ai-narrative'));else if(result.ai?.status==='unconfigured'||result.ai?.status==='not_configured')root.append(el('p','The model connection is not configured. Add the API key and model to the server environment to enable AI reasoning. Analytical tools and evidence checks have run independently.'));if(result.ai?.error)root.append(el('p',result.ai.error,'gap'));root.append(el('h3','Evidence gaps'));S.gaps.forEach(gap=>root.append(el('p',gap,'gap')));const actions=el('div','','monitor-controls');[['Review continuity','continuity'],['Compare contingencies','resolve'],['Executive briefing','executive']].forEach(([label,view])=>{const button=el('button',label,'secondary');button.addEventListener('click',()=>navigate(view));actions.append(button);});root.append(actions);renderBrief();}else if(['running','queued'].includes(job.status)){$('investigation-result').replaceChildren(el('h3','Tools are executing'),el('p','The server records each stage as it runs. Inspect the timeline for completed calculations, source checks and AI status.'));}else if(job.status==='error'||job.status==='interrupted'){$('investigation-result').replaceChildren(el('p',job.error||'This job did not complete. Its recorded events remain available for review.','gap'));}}
  async function pollJob(id,generation=++S.pollGeneration){
    clearTimeout(S.poll);
    try{
      const job=await api(`/api/mining/jobs/${encodeURIComponent(id)}`);
      if(generation!==S.pollGeneration)return;
      renderJob(job);
      const index=S.jobs.findIndex(j=>(j.id||j.job_id)===id);
      if(index>=0)S.jobs[index]=job;else S.jobs.unshift(job);
      renderJobsTable();
      if(['queued','running'].includes(job.status))S.poll=setTimeout(()=>pollJob(id,generation),1000);
      else{status(job.status==='completed'?'Investigation completed. Review evidence, contingency assumptions and human decisions.':`Investigation ${human(job.status).toLowerCase()}. Inspect the execution record.`,job.status!=='completed');refreshHistory(false);}
    }catch(error){if(generation===S.pollGeneration)status(`Investigation status unavailable: ${error.message}. Use Refresh jobs to reconnect.`,true);}
  }
  async function launch(button){return action(button,async()=>{if(S.dirty){navigate('continuity');throw new Error('Recalculate edited assumptions before launching an investigation.');}if(!S.assessment?.assessment_id)throw new Error('Load an assessment first.');setScope('mine');status('Submitting an investigation of the selected synthetic incident…');const job=await api('/api/v1/investigations',{assessment_id:S.assessment.assessment_id,use_ai:$('use-ai').checked,refresh_sources:$('refresh-with-job').checked});renderJob(job);S.jobs.unshift(job);renderJobsTable();pollJob(job.id||job.job_id);});}
  function renderJobsTable(){const root=$('jobs-table');root.replaceChildren();$('jobs-count').textContent=String(S.jobs.length);$('jobs-empty').hidden=!!S.jobs.length;S.jobs.forEach(job=>{const tr=el('tr'),id=job.id||job.job_id,name=el('td');name.append(el('strong',id?.slice(0,14)||'Job'),el('small',`${job.events?.length??'Recorded'} tool events`));const td=el('td'),button=el('button','Inspect','quiet');button.addEventListener('click',()=>action(button,async()=>{await pollJob(id);}));td.append(button);const state=el('td');state.append(badge(job.status));tr.append(name,el('td',job.assessment_id?.slice(0,12)||'Unknown'),el('td',stamp(job.created_at)),el('td',job.use_ai?'Tools + requested AI':'Analytical tools'),state,td);root.append(tr);});}
  async function refreshJobs(report=true){try{const data=await api('/api/mining/jobs');S.jobs=Array.isArray(data)?data:data.jobs||[];renderJobsTable();if(!S.job&&S.jobs.length){const latest=S.jobs.find(job=>job.assessment_id===S.assessment?.assessment_id);if(latest)pollJob(latest.id||latest.job_id);}if(report)status('Job list refreshed from the server.');}catch(error){if(report)status(error.message,true);}}
  async function refreshHistory(report=true){try{S.history=await api('/api/mining/history');const root=$('history-table');root.replaceChildren();$('history-empty').hidden=!!S.history.assessments?.length;(S.history.assessments||[]).forEach(record=>{const tr=el('tr'),name=el('td');name.append(el('strong',record.title||'Assessment'),el('small',record.assessment_id?.slice(0,16)));const count=(S.history.approvals||[]).filter(a=>a.assessment_id===record.assessment_id).length;const td=el('td'),button=el('button','Load assessment','quiet');button.addEventListener('click',()=>action(button,async()=>{const assessment=await api(`/api/mining/assessments/${encodeURIComponent(record.assessment_id)}`);clearTimeout(S.poll);S.pollGeneration++;S.job=null;S.pilotBaselineInputs=JSON.parse(JSON.stringify(assessment.scenario?.inputs||{}));S.pilotBaselineOptions=JSON.parse(JSON.stringify(assessment.scenario?.options||[]));S.pilotBaselineHours=assessment.comparison?.baseline?.hours_to_reserve??null;renderAssessment(assessment);setScope('mine');const related=S.jobs.find(j=>j.assessment_id===record.assessment_id);if(related)await pollJob(related.id||related.job_id);navigate('command');status('Saved assessment loaded with its matching decision history.');}));td.append(button);tr.append(name,el('td',stamp(record.as_of)),el('td',human(record.mode)),el('td',String(count)),td);root.append(tr);});renderDecision();renderExposure();renderBrief();if(report)status('Durable assessment and decision history refreshed.');}catch(error){if(report)status(error.message,true);}}
  async function refreshSources(button){return action(button,async()=>{status('Retrieving direct USGS catalogue context…');const data=await api('/api/mining/sources',{});S.evidence=data.evidence||[];S.gaps=data.error?[data.error]:[];S.gaps.push('Global earthquake context does not verify a weather delay, mine impact or road closure.');renderEvidence();renderBrief();$('footer-source').textContent=`USGS ${human(data.status)} · ${stamp(data.fetched_at)} · Operating inputs synthetic`;status(`USGS context ${human(data.status).toLowerCase()}. ${S.evidence.length} source records available.`,!!data.error);});}
  function project(lon,lat){return [(lon+180)*1000/360,(90-lat)*500/180];}
  function drawCamera(){$('operations-map').setAttribute('viewBox',`${camera.x} ${camera.y} ${camera.w} ${camera.h}`);renderMap();}
  function mapZoom(factor){const width=Math.max(12,Math.min(1100,camera.w*factor)),height=width*camera.h/camera.w;camera={x:camera.x+(camera.w-width)/2,y:camera.y+(camera.h-height)/2,w:width,h:height};drawCamera();}
  function renderMap(){publish();const assetRoot=$('map-assets'),routes=$('map-corridors'),context=$('map-evidence');if(!assetRoot)return;assetRoot.replaceChildren();routes.replaceChildren();context.replaceChildren();const unit=camera.w/650,enabled=$('layer-assets').checked;const siteHours=S.monitor?.weather?.sites||[];if($('layer-corridor').checked){(S.network?.routes||[]).forEach(record=>{const points=(record.coordinates||[]).filter(p=>p.length===2&&p.every(Number.isFinite)).map(p=>project(...p));if(points.length>1)routes.append(svgNode('path',{d:points.map((p,i)=>`${i?'L':'M'}${p}`).join(' '),fill:'none',stroke:'#e4b65d','stroke-width':unit*2,'stroke-dasharray':`${unit*5} ${unit*4}`}));});}if(enabled)assets.forEach((asset,index)=>{const [x,y]=project(asset.lon,asset.lat),selected=S.scope==='mine'&&S.selectedAsset===asset.id,group=svgNode('g',{class:'asset-marker'+(selected?' selected':''),tabindex:0,role:'button','aria-label':`${asset.name}, synthetic ${asset.type}`});const weather=siteHours.find(point=>point.lat===asset.lat&&point.lon===asset.lon)?.hours?.[S.weatherHour]?.[S.weatherField];const color=asset.id==='mine'?'#e9b263':Number.isFinite(weather)?weatherColor(weather,S.weatherField):'#80c6c5';if(selected)group.append(svgNode('circle',{cx:x,cy:y,r:unit*12,fill:'#e9aa4b12',stroke:'#e9aa4b35','stroke-width':unit}));group.append(svgNode('circle',{cx:x,cy:y,r:unit*7,fill:'none',stroke:selected?'#f3d7a4':'#678b8a','stroke-width':unit,class:'asset-ring'}));group.append(asset.id==='mine'?svgNode('rect',{x:x-unit*3,y:y-unit*3,width:unit*6,height:unit*6,fill:color,transform:`rotate(45 ${x} ${y})`}):svgNode('circle',{cx:x,cy:y,r:unit*3,fill:color}));if(S.scope==='mine'){const label=svgNode('text',{x:x+unit*12,y:y-unit*8,class:'asset-label'},asset.label);label.style.fontSize=`${unit*11}px`;group.append(label);const detail=svgNode('text',{x:x+unit*12,y:y+unit*4,fill:'#829da6'},asset.id==='mine'?`${hours(baseline().hours_to_reserve)} reserve threshold`:'Synthetic asset');detail.style.fontSize=`${unit*8}px`;group.append(detail);}const select=()=>{selectAsset(asset.id);if(S.scope==='global')setScope('mine');};group.addEventListener('click',select);group.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();select();}});assetRoot.append(group);});if($('layer-context').checked)S.evidence.filter(item=>Number.isFinite(item.lat)&&Number.isFinite(item.lon)).forEach(item=>{const [x,y]=project(item.lon,item.lat),group=svgNode('g',{tabindex:0,role:'button','aria-label':item.title||'USGS event',class:'asset-marker'});group.append(svgNode('circle',{cx:x,cy:y,r:unit*4,fill:'#b7aa88',stroke:'#d6c49e','stroke-width':unit*.8}),svgNode('title',{},`${item.title} · ${stamp(item.observed_at)} · Mine impact unverified`));const inspect=()=>{navigate('intelligence');status(`${item.title}. Source report only; no mine impact verified.`);};group.addEventListener('click',inspect);group.addEventListener('keydown',e=>{if(e.key==='Enter')inspect();});context.append(group);});}
  async function loadGeography(){try{const response=await fetch('/assets/mining-world.geojson');if(!response.ok)throw new Error('Geography unavailable');const geo=await response.json(),root=$('map-countries');S.geography=geo;publish();root.replaceChildren();const ringPath=ring=>ring.filter(point=>Array.isArray(point)&&Number.isFinite(point[0])&&Number.isFinite(point[1])).map((point,index)=>{const [x,y]=project(point[0],point[1]);return `${index?'L':'M'}${x.toFixed(3)},${y.toFixed(3)}`;}).join(' ')+'Z';(geo.features||[]).forEach(feature=>{const shape=feature.geometry;if(!shape)return;const polygons=shape.type==='Polygon'?[shape.coordinates]:shape.type==='MultiPolygon'?shape.coordinates:[];const path=svgNode('path',{d:polygons.map(polygon=>polygon.map(ringPath).join(' ')).join(' '),class:'country'});path.append(svgNode('title',{},feature.properties?.ADMIN||feature.properties?.name||'Country'));root.append(path);});const labels=[['Côte d’Ivoire',-5.3,8.4],['Ghana',-1.3,7.9],['Guinea',-10.8,10.1],['Liberia',-9.3,6.5],['Burkina Faso',-2,12.4],['Mali',-6,16.3]];$('map-country-labels').replaceChildren(...labels.map(([name,lon,lat])=>{const [x,y]=project(lon,lat);return svgNode('text',{x,y,class:'country-label'},name);}));$('geometry-status').textContent='Natural Earth / reference geography';}catch(error){$('geometry-status').textContent='Geography unavailable / asset list retained';status('Map geography unavailable. Use Operations for the accessible asset register.',true);}}
  function weatherColor(value,field){if(!Number.isFinite(value))return '#283743';const ranges={rain_mm:[0,8],wind_kmh:[0,60],temp_c:[15,40],pressure_hpa:[990,1035],rh_pct:[20,100]},range=ranges[field]||[0,10],ratio=Math.max(0,Math.min(1,(value-range[0])/(range[1]-range[0])));if(ratio<.5)return `rgb(${Math.round(27+ratio*70)},${Math.round(70+ratio*110)},${Math.round(78+ratio*100)})`;return `rgb(${Math.round(80+ratio*135)},${Math.round(132+ratio*28)},${Math.round(125-ratio*55)})`;}
  const fieldLabel=()=>({rain_mm:'Preceding-hour precipitation / mm',wind_kmh:'Wind / km/h',temp_c:'Temperature / °C',pressure_hpa:'Pressure / hPa',rh_pct:'Relative humidity / %'})[S.weatherField];
  function renderMonitorStatus(){
    const monitor=S.monitor;
    $('monitor-state').textContent=human(monitor?.status||'not_checked');$('monitor-state').className='state '+(monitor?.status||'');$('monitor-toggle').textContent=monitor?.enabled?'Pause monitoring':'Enable monitoring';$('monitor-timing').textContent=`${monitor?.enabled?'Monitoring enabled':'Monitoring paused'} · Last ${stamp(monitor?.last_check_at)} · Next ${stamp(monitor?.next_check_at)}`;$('queue-refresh').textContent='Refresh source context';document.querySelector('.queue-foot p').textContent=monitor?.enabled?`Point-weather monitoring enabled / ${Math.round((monitor.interval_seconds||900)/60)} minute interval. No verified road status.`:'No continuous monitoring enabled. Source checks are explicit.';
  }
  function renderWeather(){renderMonitorStatus();const monitor=S.monitor,weather=monitor?.weather,sites=weather?.sites||[];const root=$('weather-stations');root.replaceChildren();if(!sites.length){root.append(el('p',monitor?.error||'Forecast points unavailable. Enable monitoring to request a real forecast.','empty'));$('weather-site-title').textContent='Forecast data unavailable';$('forecast-summary').replaceChildren();$('forecast-matrix').replaceChildren(el('p','No forecast data. The interface does not substitute generated weather.','empty'));$('weather-chart').replaceChildren();$('weather-hour-label').textContent='No forecast loaded';}else{S.weatherSite=Math.min(S.weatherSite,sites.length-1);const maxHours=Math.max(...sites.map(site=>site.hours?.length||0));S.weatherHour=Math.min(S.weatherHour,Math.max(maxHours-1,0));$('weather-hour').max=String(Math.max(maxHours-1,0));$('weather-hour').value=String(S.weatherHour);sites.forEach((site,index)=>{const button=el('button','',''+(index===S.weatherSite?'selected':'')),name=el('span',site.name);name.append(el('small',`${site.lat}°, ${site.lon}° / illustrative location`));button.append(name,el('span',fmt(site.hours?.[S.weatherHour]?.[S.weatherField])));button.addEventListener('click',()=>{S.weatherSite=index;S.selectedAsset=assets.find(asset=>asset.lat===site.lat&&asset.lon===site.lon)?.id||S.selectedAsset;renderWeather();renderMap();});root.append(button);});const site=sites[S.weatherSite],hour=site.hours?.[S.weatherHour]||{};$('weather-site-title').textContent=`${site.name} / ${fieldLabel()}`;$('weather-hour-label').textContent=stamp(hour.time);$('forecast-summary').replaceChildren();[['Precipitation',`${fmt(hour.rain_mm)} mm`],['Wind',`${fmt(hour.wind_kmh)} km/h`],['Temperature',`${fmt(hour.temp_c)} °C`],['Pressure',`${fmt(hour.pressure_hpa)} hPa`]].forEach(([name,value])=>{const div=el('div',name);div.append(el('strong',value));$('forecast-summary').append(div);});drawWeatherChart(site.hours||[]);const table=el('table'),head=el('thead'),row=el('tr');row.append(el('th','Forecast point'));for(let i=0;i<maxHours;i++){const h=el('th',i%6===0?`+${i}h`:'');h.scope='col';row.append(h);}head.append(row);table.append(head);const body=el('tbody');sites.forEach((point,index)=>{const tr=el('tr');tr.append(el('th',point.name));(point.hours||[]).forEach((record,hourIndex)=>{const td=el('td'),value=record[S.weatherField],button=el('button',Number.isFinite(value)?fmt(value):'—',(hourIndex===S.weatherHour?'selected ':'')+(!Number.isFinite(value)?'unknown':''));if(Number.isFinite(value))button.style.background=weatherColor(value,S.weatherField);button.title=`${point.name}, ${stamp(record.time)}, ${fieldLabel()}: ${fmt(value)}`;button.setAttribute('aria-label',button.title);button.addEventListener('click',()=>{S.weatherSite=index;S.weatherHour=hourIndex;renderWeather();renderMap();});td.append(button);tr.append(td);});body.append(tr);});table.append(body);$('forecast-matrix').replaceChildren(table);}const health=$('weather-source-health');health.replaceChildren(el('p',`Source: ${human(weather?.status||'unavailable')}`));if(weather?.error)health.append(el('p',weather.error));if(weather?.freshness_notice)health.append(el('p',weather.freshness_notice));health.append(el('p','Forecast values at illustrative coordinates; no operational impact is verified.'));const provenance=$('weather-provenance');provenance.replaceChildren();if(weather){provenance.append(el('p',`${weather.model||'Forecast model'} · Retrieved ${stamp(weather.fetched_at)} · Model initialization ${weather.model_run_at?stamp(weather.model_run_at):'not supplied by provider'}`),el('p',`${weather.temporal_resolution||'Point forecast'} · ${weather.precipitation_period||'Preceding-hour precipitation'} · ${weather.service_use||'Evaluation use'}`));const url=safeURL(weather.source_url);if(url){const a=el('a','Source documentation & attribution');a.href=url;a.target='_blank';a.rel='noopener noreferrer';provenance.append(a);}}renderMap();}
  function drawWeatherChart(series){const svg=$('weather-chart');svg.replaceChildren();const values=series.map(h=>h[S.weatherField]).filter(Number.isFinite);if(!values.length){svg.append(svgNode('text',{x:25,y:85,fill:'#8298a9','font-size':11},'Selected measurement unavailable from provider.'));return;}const min=Math.min(...values),max=Math.max(...values),spread=Math.max(max-min,1),low=min-spread*.12,high=max+spread*.12,x=i=>45+i/Math.max(series.length-1,1)*665,y=value=>135-(value-low)/(high-low)*110;for(let i=0;i<4;i++){const value=low+(high-low)*i/3;svg.append(svgNode('line',{x1:45,x2:710,y1:y(value),y2:y(value),stroke:'#2b4250','stroke-width':1}),svgNode('text',{x:37,y:y(value)+3,fill:'#7896a8','font-size':8,'text-anchor':'end'},fmt(value)));}let d='',active=false;series.forEach((record,i)=>{const value=record[S.weatherField];if(Number.isFinite(value)){d+=`${active?'L':'M'}${x(i)},${y(value)} `;active=true;}else active=false;});svg.append(svgNode('path',{d,fill:'none',stroke:'#6edcdd','stroke-width':2}));const selected=series[S.weatherHour]?.[S.weatherField];svg.append(svgNode('line',{x1:x(S.weatherHour),x2:x(S.weatherHour),y1:15,y2:135,stroke:'#e9b66c','stroke-dasharray':'3 3'}));if(Number.isFinite(selected))svg.append(svgNode('circle',{cx:x(S.weatherHour),cy:y(selected),r:4,fill:'#e8be81'}));[0,12,24,36,series.length-1].filter((value,index,array)=>value<series.length&&array.indexOf(value)===index).forEach(i=>svg.append(svgNode('text',{x:x(i),y:157,fill:'#7b9aab','font-size':9,'text-anchor':'middle'},`+${i}h`)));}
  async function refreshMonitor(report=true){try{S.monitor=await api('/api/mining/monitor');renderMonitorStatus();const signature=JSON.stringify(S.monitor);if(signature!==S.weatherSignature||report){S.weatherSignature=signature;if(S.view==='intelligence')renderWeather();else renderMap();}if(report)status('Forecast monitor status refreshed. Original source timestamps retained.');}catch(error){if(report)status(error.message,true);}clearTimeout(S.monitorTimer);S.monitorTimer=setTimeout(()=>refreshMonitor(false),10000);}
  function search(){const query=$('global-search').value.trim().toLowerCase(),root=$('search-results');root.replaceChildren();if(!query){root.hidden=true;$('global-search').setAttribute('aria-expanded','false');return;}const matches=[...assets.map(asset=>({title:asset.name,detail:`Synthetic ${asset.type}`,action:()=>{setScope('mine');selectAsset(asset.id);navigate('operations');}})),...S.evidence.map(record=>({title:record.title,detail:'Source evidence / impact unverified',action:()=>navigate('intelligence')})),...S.jobs.map(job=>({title:`Investigation ${job.id||job.job_id}`,detail:`${human(job.status)} / actual tool events`,action:()=>{navigate('agents');pollJob(job.id||job.job_id);}})),...Object.entries(views).map(([key,value])=>({title:value[0],detail:'Platform workspace',action:()=>navigate(key)}))].filter(item=>`${item.title} ${item.detail}`.toLowerCase().includes(query)).slice(0,12);if(!matches.length)root.append(el('p','No matching assets, sources, jobs or views.','empty'));matches.forEach(item=>{const button=el('button',item.title);button.append(el('small',item.detail));button.addEventListener('click',()=>{item.action();root.hidden=true;$('global-search').value='';$('global-search').setAttribute('aria-expanded','false');});root.append(button);});root.hidden=false;$('global-search').setAttribute('aria-expanded','true');}
  function download(content,name,type){const blob=new Blob([content],{type}),url=URL.createObjectURL(blob),link=el('a');link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  async function loadDemo(){clearTimeout(S.poll);S.pollGeneration++;S.job=null;S.evidence=[];S.gaps=[];S.pilotScenarioNote='';const data=await api('/api/mining/demo');S.pilotBaselineInputs=JSON.parse(JSON.stringify(data.scenario?.inputs||{}));S.pilotBaselineOptions=JSON.parse(JSON.stringify(data.scenario?.options||[]));S.pilotBaselineHours=data.comparison?.baseline?.hours_to_reserve??null;renderAssessment(data);$('job-state').textContent='Idle';$('activity-title').textContent='Trace the disruption';$('activity-description').textContent='Launch an investigation to connect source evidence, continuity and contingency options.';['activity-events','investigation-events','agent-events'].forEach(id=>$(id).replaceChildren(el('p','No investigation job selected. Launch a job or inspect a previous run.','empty')));status(PILOT?'Synthetic demonstration assessment loaded. Scenario assumptions, not predictions.':'Assessment loaded. Global intelligence is available; select the fictional mine to inspect continuity.');if(!PILOT){refreshHistory(false);refreshJobs(false);}}
  document.querySelectorAll('[data-view]').forEach(button=>button.addEventListener('click',()=>navigate(button.dataset.view)));
  document.querySelectorAll('[data-go]').forEach(button=>button.addEventListener('click',()=>navigate(button.dataset.go)));
  function restoreRoute(){if(location.hash==='#main')return;const [view,query]=location.hash.slice(1).split('?'),params=new URLSearchParams(query),scope=params.get('scope')||'global';S.selectedAsset=params.get('asset')||'mine';S.selectedEntity=params.get('entity');if(PILOT){setScope('mine');S.pilotScrollTarget=['readings','audit'].includes(view)?view:null;navigate('continuity',false);if(S.pilotPrincipal&&S.pilotScrollTarget)pilotSection(S.pilotScrollTarget);return;}if(scope==='global')navigate('command',false);setScope(scope);if(view!=='workflows')navigate(view,false);}
  window.addEventListener('popstate',restoreRoute);window.addEventListener('hashchange',restoreRoute);
  document.querySelector('a.skip').addEventListener('click',event=>{event.preventDefault();$('main').focus();$('main').scrollIntoView({block:'start'});});
  $('scope-select').addEventListener('change',event=>{setScope(event.target.value);navigate(S.view);});
  $('global-search').addEventListener('input',search);
  $('global-search').addEventListener('keydown',event=>{if(event.key==='Escape'){$('search-results').hidden=true;$('global-search').setAttribute('aria-expanded','false');}if(event.key==='ArrowDown'){$('search-results').querySelector('button')?.focus();event.preventDefault();}});
  $('search-results').addEventListener('keydown',event=>{const buttons=[...$('search-results').querySelectorAll('button')],index=buttons.indexOf(document.activeElement);if(event.key==='ArrowDown'||event.key==='ArrowUp'){buttons[(index+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length]?.focus();event.preventDefault();}if(event.key==='Escape'){$('search-results').hidden=true;$('global-search').focus();}});
  document.addEventListener('click',event=>{if(!event.target.closest('.shared-search')){$('search-results').hidden=true;$('global-search').setAttribute('aria-expanded','false');}});
  $('queue-all').addEventListener('click',()=>{S.queue='all';renderQueue();});$('queue-evidence').addEventListener('click',()=>{S.queue='evidence';renderQueue();});
  $('launch-main').addEventListener('click',event=>launch(event.currentTarget));$('launch-investigation').addEventListener('click',event=>launch(event.currentTarget));$('open-investigations').addEventListener('click',()=>navigate('investigations'));
  $('reset-demo').addEventListener('click',event=>action(event.currentTarget,loadDemo));
  $('pilot-login-form')?.addEventListener('submit',event=>{event.preventDefault();action(event.submitter,()=>pilotLogin($('pilot-email').value.trim(),$('pilot-password').value));});
  $('pilot-manual-form')?.addEventListener('submit',event=>{event.preventDefault();action(event.submitter,submitPilotManual);});
  $('pilot-csv-form')?.addEventListener('submit',event=>{event.preventDefault();action(event.submitter,()=>submitPilotCsv($('pilot-csv-file')));});
  $('pilot-logout')?.addEventListener('click',event=>action(event.currentTarget,async()=>{try{await pilotRequest('/api/pilot/logout',{method:'POST',body:{}});}catch{}S.pilotPrincipal=null;S.pilotSites=[];S.pilotSiteId=null;S.pilotRunway=null;S.pilotReadings=[];S.pilotAudit=null;renderPilotHero();renderPilotWorkspace();pilotShowLogin('Signed out.');}));
  $('pilot-refresh')?.addEventListener('click',event=>action(event.currentTarget,async()=>{await loadPilotData();setPilotEntryStatus('Pilot data refreshed.');}));
  $('refresh-sources').addEventListener('click',event=>refreshSources(event.currentTarget));$('queue-refresh').addEventListener('click',event=>refreshSources(event.currentTarget));
  $('refresh-jobs').addEventListener('click',event=>action(event.currentTarget,()=>refreshJobs()));$('refresh-history').addEventListener('click',event=>action(event.currentTarget,()=>refreshHistory()));
  $('fuel-form').addEventListener('input',()=>{S.dirty=true;S.selectedOption=null;$('input-state').textContent='Edited / recalculate';$('approval-form').hidden=true;$('approval-empty').hidden=false;if(PILOT)renderPilotHero();status('Assumptions edited. Recalculate before investigation or contingency review.');});
  $('fuel-form').addEventListener('submit',event=>{event.preventDefault();action(event.submitter,async()=>{if(!S.scenario)throw new Error('Load an assessment first.');S.pilotScenarioNote='';const inputs={...S.scenario.inputs};fields.forEach(([key])=>inputs[key]=$(`input-${key}`).valueAsNumber);inputs.preserve_reserve=$('preserve-reserve').checked;const planned=window.AtlasIQPlanning?window.AtlasIQPlanning.collect(inputs):inputs;const options=S.scenario.options.map((option,index)=>{const revised={...option,overrides:{...option.overrides}};document.querySelectorAll(`[data-option-toggle="${index}"]`).forEach(toggle=>{const arrival=toggle.dataset.overrideGroup==='arrival',keys=arrival?['delivery_hours','delivery_l']:['consumption_lph'];keys.forEach(key=>delete revised.overrides[key]);if(toggle.checked)delete revised.overrides[arrival?'deliveries':'burn_schedule'];});document.querySelectorAll(`[data-option="${index}"]`).forEach(input=>{const toggle=input.dataset.overrideGroup?document.querySelector(`[data-option-toggle="${index}"][data-override-group="${input.dataset.overrideGroup}"]`):null;if(input.dataset.key==='cost_aud')revised.cost_aud=input.valueAsNumber;else if(toggle?.checked)revised.overrides[input.dataset.key]=input.valueAsNumber;});return revised;});const data=await api('/api/v1/continuity/scenarios',{inputs:planned,options});clearTimeout(S.poll);S.pollGeneration++;S.job=null;S.pilotBaselineInputs=JSON.parse(JSON.stringify(data.scenario?.inputs||planned));S.pilotBaselineOptions=JSON.parse(JSON.stringify(data.scenario?.options||options));S.pilotBaselineHours=data.comparison?.baseline?.hours_to_reserve??null;renderAssessment(data);if(!PILOT)refreshHistory(false);status('Assessment recalculated. Evidence and approvals must be reviewed against the new assumptions.');});});
  $('approval-form').addEventListener('submit',event=>{event.preventDefault();action(event.submitter,async()=>{if(S.dirty)throw new Error('Recalculate edited assumptions before approval.');if(!S.selectedOption)throw new Error('Choose a contingency option first.');const decision=await api('/api/mining/approval',{assessment_id:S.assessment.assessment_id,option_id:S.selectedOption,decision:$('decision').value,reviewer:$('reviewer').value.trim(),reason:$('reason').value.trim()});S.assessment.approval=decision;S.history.approvals.unshift(decision);$('approval-status').textContent=`${human(decision.decision)} recorded. No supplier instruction, purchase or external action executed.`;$('approval-form').hidden=true;$('approval-empty').hidden=true;renderDecision();renderExposure();renderBrief();status('Human planning decision saved to the audit record.');refreshHistory(false);});});
  $('login-form').addEventListener('submit',event=>{event.preventDefault();action(event.submitter,async()=>{await api('/api/login',{token:$('access-token').value});$('access-token').value='';$('login-panel').hidden=true;await loadDemo();if(!PILOT)refreshMonitor(false);});});
  $('download-assessment').addEventListener('click',()=>{if(!S.assessment)return;download(JSON.stringify({...S.assessment,decision:selectedDecision(),external_intelligence:S.externalBrief||null,sensitivity:!S.dirty&&S.sensitivity?.assessment_id===S.assessment.assessment_id?S.sensitivity:null,investigation:S.job?.assessment_id===S.assessment.assessment_id?S.job.result:null},null,2),'atlasiq-assessment.json','application/json');});
  $('download-brief').addEventListener('click',()=>{renderBrief();download(S.briefText,'atlasiq-executive-brief.txt','text/plain');});
  $('monitor-toggle').addEventListener('click',event=>action(event.currentTarget,async()=>{S.monitor=await api('/api/mining/monitor',{enabled:!S.monitor?.enabled});renderWeather();status(S.monitor.enabled?'Independent point-weather monitoring enabled. Source checks run while the server is active.':'Point-weather monitoring paused. Retained timestamps and previous data remain visible.');refreshMonitor(false);}));
  $('monitor-refresh').textContent='Refresh forecast status';$('monitor-refresh').addEventListener('click',event=>action(event.currentTarget,()=>refreshMonitor()));
  $('weather-field').addEventListener('change',event=>{S.weatherField=event.target.value;renderWeather();});
  $('weather-hour').addEventListener('input',event=>{S.weatherHour=Number(event.target.value);renderWeather();});
  ['layer-assets','layer-corridor','layer-context'].forEach(id=>$(id).addEventListener('change',renderMap));
  $('map-in').addEventListener('click',()=>mapZoom(.7));$('map-out').addEventListener('click',()=>mapZoom(1.4));
  $('map-fit').addEventListener('click',()=>{camera={x:471,y:221,w:31,h:22};drawCamera();});$('map-world').addEventListener('click',()=>{camera={x:0,y:0,w:1000,h:500};drawCamera();});
  const map=$('operations-map');map.addEventListener('pointerdown',event=>{if(event.target.closest('.asset-marker'))return;drag={x:event.clientX,y:event.clientY,camera:{...camera},id:event.pointerId};map.setPointerCapture(event.pointerId);});map.addEventListener('pointermove',event=>{if(!drag)return;const bounds=map.getBoundingClientRect(),scale=Math.max(drag.camera.w/bounds.width,drag.camera.h/bounds.height);camera={...drag.camera,x:drag.camera.x-(event.clientX-drag.x)*scale,y:drag.camera.y-(event.clientY-drag.y)*scale};map.setAttribute('viewBox',`${camera.x} ${camera.y} ${camera.w} ${camera.h}`);});const stopDrag=()=>{if(drag){drag=null;renderMap();}};map.addEventListener('pointerup',stopDrag);map.addEventListener('pointercancel',stopDrag);map.addEventListener('wheel',event=>{if(!event.ctrlKey)return;event.preventDefault();mapZoom(event.deltaY>0?1.12:.89);},{passive:false});map.addEventListener('keydown',event=>{const delta=camera.w*.1;if(event.key==='+'||event.key==='=')mapZoom(.8);else if(event.key==='-')mapZoom(1.25);else if(event.key==='ArrowLeft')camera.x-=delta;else if(event.key==='ArrowRight')camera.x+=delta;else if(event.key==='ArrowUp')camera.y-=delta;else if(event.key==='ArrowDown')camera.y+=delta;else return;event.preventDefault();drawCamera();});
  function addHoursStamp(base, value){
    if (!Number.isFinite(value)) return null;
    const start = new Date(base);
    if (Number.isNaN(start.getTime())) return null;
    return new Date(start.getTime() + value * 3600000).toLocaleString('en-AU', {timeZone:'Australia/Perth', weekday:'short', day:'2-digit', month:'short', hour:'2-digit', minute:'2-digit', hour12:false}) + ' AWST';
  }
  function deliverySummary(inputs){
    const planned = Number.isFinite(inputs?.delivery_hours) && Number.isFinite(inputs?.delivery_l)
      ? {hours:inputs.delivery_hours, quantity_l:inputs.delivery_l, confirmed:true}
      : null;
    const rows = Array.isArray(inputs?.deliveries) ? inputs.deliveries.filter(row => Number.isFinite(row?.hours)) : [];
    if (rows.length) {
      const next = rows.slice().sort((a,b) => a.hours - b.hours)[0];
      return {text:`${fmt(next.hours)} h · ${fmt(next.quantity_l)} L · ${next.confirmed ? 'confirmed in scenario' : 'unconfirmed in scenario'}${rows.length > 1 ? ` (+${rows.length - 1} more arrival${rows.length > 2 ? 's' : ''})` : ''}`, hours:next.hours, quantity:next.quantity_l};
    }
    if (planned) return {text:`${fmt(planned.hours)} h · ${fmt(planned.quantity_l)} L · planning assumption (supplier confirmation unverified)`, hours:planned.hours, quantity:planned.quantity_l};
    return {text:'No delivery in this scenario', hours:null, quantity:null};
  }
  async function pilotRequest(path, options={}){
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 90000);
    try {
      const method = options.method || 'GET';
      const headers = {};
      if (options.raw !== undefined) headers['Content-Type'] = options.contentType || 'text/plain';
      else if (options.body !== undefined) headers['Content-Type'] = 'application/json';
      if (method !== 'GET') headers['X-AtlasIQ-Token'] = document.querySelector('meta[name="atlasiq-token"]')?.content || '';
      const response = await fetch(path, { method, credentials:'same-origin', headers,
        body: options.raw !== undefined ? options.raw : (options.body !== undefined ? JSON.stringify(options.body) : undefined),
        signal: controller.signal });
      let data = {};
      try { data = await response.json(); } catch { /* non-JSON error body */ }
      return { ok: response.ok, status: response.status, data };
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('Request timed out. Retry when the service is available.');
      throw error;
    } finally { clearTimeout(timeout); }
  }
  function setPilotEntryStatus(message, error=false){
    const node = $('pilot-entry-status');
    if (node) { node.textContent = message || ''; node.classList.toggle('error', !!error); }
    status(message || '', !!error);
  }
  function renderPilotErrors(title, rows){
    const root = $('pilot-row-errors'); if (!root) return;
    root.replaceChildren();
    if (!rows || !rows.length) { root.hidden = true; return; }
    root.append(el('strong', title || 'Please fix these errors'));
    const list = el('ul');
    rows.forEach(text => list.append(el('li', text)));
    root.append(list);
    root.hidden = false;
  }
  function pilotShowLogin(message='', isError=false){
    S.pilotPrincipal = null;
    const hero = $('pilot-hero'), workspace = $('pilot-workspace'), panel = $('pilot-login-panel');
    if (hero) hero.hidden = true;
    if (workspace) workspace.hidden = true;
    const sessionLabel = $('pilot-session-label'); if (sessionLabel) sessionLabel.textContent = '—';
    if (panel) panel.hidden = false;
    const note = $('pilot-login-status');
    if (note) { note.textContent = message || ''; note.classList.toggle('error', !!isError); }
    status(message || 'Sign in with your pilot account to continue.', !!isError);
  }
  function pilotRequireLogin(){ pilotShowLogin('Your session has ended. Sign in again.', true); }
  function selectPilotSite(siteId){
    S.pilotSiteId = siteId;
    const input = $('pilot-site-id'); if (input) input.value = siteId;
    hidePilotErrors();
    loadPilotData().catch(error => setPilotEntryStatus(`Pilot data unavailable: ${error.message}`, true));
  }
  function pilotSection(target){
    if (!PILOT) return;
    if (target === 'readings' || target === 'audit') {
      const node = $(target === 'readings' ? 'pilot-readings-section' : 'pilot-audit-section');
      if (node) { node.scrollIntoView({ behavior:'smooth', block:'start' }); try { node.focus({ preventScroll:true }); } catch {} }
    } else {
      window.scrollTo({ top:0, behavior:'smooth' });
    }
  }
  function hidePilotErrors(){ const root = $('pilot-row-errors'); if (root) { root.hidden = true; root.replaceChildren(); } }
  async function loadPilotData(){
    if (!PILOT || !S.pilotPrincipal) return;
    const sitesRes = await pilotRequest('/api/pilot/sites');
    if (sitesRes.status === 401) { pilotRequireLogin(); return; }
    if (!sitesRes.ok) throw new Error(sitesRes.data?.error || `Pilot sites unavailable (${sitesRes.status}).`);
    S.pilotSites = Array.isArray(sitesRes.data?.items) ? sitesRes.data.items : [];
    if (!S.pilotSiteId || !S.pilotSites.some(site => site.site_id === S.pilotSiteId)) {
      const sorted = S.pilotSites.slice().sort((a,b) => String(b.latest_measured_at || '').localeCompare(String(a.latest_measured_at || '')));
      S.pilotSiteId = sorted[0]?.site_id || null;
    }
    if (S.pilotSiteId) {
      const encoded = encodeURIComponent(S.pilotSiteId);
      const [runwayRes, readingsRes] = await Promise.all([
        pilotRequest(`/api/pilot/sites/${encoded}/runway`),
        pilotRequest(`/api/pilot/readings?site_id=${encoded}&limit=50`)]);
      if (runwayRes.status === 401 || readingsRes.status === 401) { pilotRequireLogin(); return; }
      if (!runwayRes.ok) throw new Error(runwayRes.data?.error || `Runway unavailable (${runwayRes.status}).`);
      if (!readingsRes.ok) throw new Error(readingsRes.data?.error || `Readings unavailable (${readingsRes.status}).`);
      S.pilotRunway = runwayRes.data; S.pilotReadings = Array.isArray(readingsRes.data?.items) ? readingsRes.data.items : [];
    } else { S.pilotRunway = null; S.pilotReadings = []; }
    const auditRes = await pilotRequest('/api/pilot/audit');
    if (auditRes.status === 401) { pilotRequireLogin(); return; }
    S.pilotAudit = auditRes.ok ? auditRes.data : null;
    renderPilotHero(); renderPilotWorkspace();
  }
  async function checkPilotSession(){
    try {
      const res = await pilotRequest('/api/pilot/session');
      if (!res.ok || !res.data?.principal) {
        pilotShowLogin(res.status === 401 ? '' : (res.data?.error || 'Pilot session unavailable.'), res.status !== 401);
        return;
      }
      S.pilotPrincipal = res.data.principal;
      const panel = $('pilot-login-panel'); if (panel) panel.hidden = true;
      await loadPilotData();
      if (S.pilotScrollTarget) { pilotSection(S.pilotScrollTarget); S.pilotScrollTarget = null; }
      status('Pilot workspace loaded. Readings are user-entered and unverified; runway is deterministic arithmetic, not a prediction.');
    } catch (error) { pilotShowLogin(`Pilot sign-in unavailable: ${error.message}`, true); }
  }
  function renderPilotHero(){
    if (!PILOT) return;
    const hero = $('pilot-hero'); if (!hero) return;
    const set = (id, text) => { const n = $(id); if (n) n.textContent = text; };
    set('shell-health','Prototype · pilot workspace');
    set('footer-source','Operational data: pilot-entered, unverified · Prototype');
    if (!S.pilotPrincipal) { hero.hidden = true; return; }
    hero.hidden = false;
    const run = S.pilotRunway, r = run?.runway || null, a = r?.assumptions || {};
    const staleBadge = $('pilot-stale-badge');
    if (!run) {
      set('pilot-site-label','No pilot readings yet');
      set('pilot-data-badge','Prototype · no readings yet');
      set('pilot-hours','—'); $('pilot-hours')?.classList.add('text-small');
      set('pilot-when','Add a manual reading or upload a CSV to calculate the first runway.');
      if (staleBadge) staleBadge.hidden = true;
      set('pilot-asof','—'); set('pilot-imported-note','');
      set('pilot-tank-figures','—'); const fill = $('pilot-tank-fill'), marker = $('pilot-tank-reserve');
      if (fill) fill.style.width = '0%'; if (marker) marker.hidden = true;
      set('pilot-reserve-legend','Reserve line: —'); set('pilot-capacity-legend','Tank capacity: —');
      const row = (label, value) => { const wrap = el('div','','pilot-assumption'); wrap.append(el('dt',label), el('dd',value)); return wrap; };
      const root = $('pilot-assumptions'); if (root) root.replaceChildren(row('Next step','Add a reading below or upload a CSV. No synthetic demo values are substituted for your pilot workspace.'));
      set('pilot-delivery','—'); set('pilot-deadline','—');
      return;
    }
    const site = run.site_id || S.pilotSiteId || '—';
    set('pilot-site-label', `${site} · Pilot workspace`);
    set('pilot-data-badge','Prototype · pilot-entered reading (unverified)');
    const hoursVal = r.hours_to_reserve;
    const hoursNode = $('pilot-hours');
    if (Number.isFinite(hoursVal)) { hoursNode.textContent = fmt(hoursVal); hoursNode.classList.remove('text-small'); }
    else if (hoursVal === null) { hoursNode.textContent = 'Not reached in horizon'; hoursNode.classList.add('text-small'); }
    else { hoursNode.textContent = 'Unavailable'; hoursNode.classList.add('text-small'); }
    const when = addHoursStamp(run.measured_at, hoursVal);
    set('pilot-when', r.already_below_reserve ? 'Reading is already at or below the minimum reserve — no runway buffer remains.' :
      (when ? `Minimum reserve reached about ${when} on this model's clock (from the reading measured ${stamp(run.measured_at)})` :
        (hoursVal === null ? 'Reserve threshold not reached within the modelled horizon' :
          (Number.isFinite(hoursVal) ? 'Reserve time unavailable: measurement timestamp missing or invalid' : 'Runway unavailable: reading result incomplete or invalid'))));
    if (staleBadge) { staleBadge.hidden = !run.stale; staleBadge.textContent = 'Reading older than 24 h — add a current reading'; }
    set('pilot-asof', stamp(run.measured_at));
    set('pilot-imported-note', `Imported ${stamp(run.imported_at)} by ${run.measured_by || 'unknown'} (${run.source || 'unknown'}).`);
    const reading = (S.pilotReadings || []).find(item => item.id === run.reading_id) || (S.pilotReadings || [])[0] || {};
    const capacity = Number(reading.tank_capacity_l);
    const capacityKnown = Number.isFinite(capacity) && capacity > 0;
    const fuel = Number.isFinite(a.fuel_level_l) ? a.fuel_level_l : 0;
    const reserve = Number.isFinite(a.reserve_l) ? a.reserve_l : 0;
    const scale = capacityKnown ? capacity : Math.max(fuel, reserve, 1);
    const fillPct = Math.max(0, Math.min(100, (fuel / scale) * 100));
    const reservePct = Math.max(0, Math.min(100, (reserve / scale) * 100));
    const fill = $('pilot-tank-fill'), marker = $('pilot-tank-reserve');
    if (fill) fill.style.width = `${fillPct}%`;
    if (marker) { marker.style.left = `${reservePct}%`; marker.hidden = reserve <= 0; }
    const bar = $('pilot-tank-bar');
    if (bar) bar.setAttribute('aria-label', `Fuel level ${fmt(fuel)} litres against ${capacityKnown ? 'capacity ' + fmt(capacity) + ' litres' : 'a bar scaled to current stock'}; reserve line ${fmt(reserve)} litres`);
    set('pilot-tank-figures', `${fmt(fuel)} L stock · reserve ${fmt(reserve)} L`);
    set('pilot-reserve-legend', `Reserve line: ${fmt(reserve)} L${reserve <= 0 ? ' (no reserve buffer set)' : ''}`);
    set('pilot-capacity-legend', capacityKnown ? `Tank capacity: ${fmt(capacity)} L` : 'Tank capacity: not specified — bar scaled to current stock');
    const deliveryText = reading.next_delivery_at
      ? `${stamp(reading.next_delivery_at)} · ${fmt(reading.next_delivery_l)} L · ${reading.delivery_confirmed ? 'confirmed in reading (unverified)' : 'unconfirmed — not counted'}`
      : 'No delivery in this reading';
    const row = (label, value) => { const wrap = el('div','','pilot-assumption'); wrap.append(el('dt',label), el('dd',value)); return wrap; };
    const rows = [
      ['Current stock', `${fmt(a.fuel_level_l)} L — measured ${stamp(run.measured_at)} by ${run.measured_by || 'unknown'}; user-entered reading, not independently verified`],
      ['Burn rate', `${fmt(a.burn_lph)} L/h — stated reading assumption`],
      ['Minimum reserve', `${fmt(a.reserve_l)} L — advisory threshold in this reading`],
      ['Tank capacity', capacityKnown ? `${fmt(capacity)} L` : 'Not specified'],
      ['Next planned delivery', deliveryText],
      ['Physical empty', `${fmt(r.hours_to_empty)} h to zero fuel (model arithmetic)`],
      ['Data source', `${run.source || 'unknown'} · reading ${String(run.reading_id || '').slice(0,14)}${run.stale ? ' · older than 24 h' : ''}`]
    ];
    if (Number.isFinite(r.hours_to_reserve_with_confirmed_delivery)) rows.push(['Runway incl. confirmed delivery', `${fmt(r.hours_to_reserve_with_confirmed_delivery)} h — assumes the stated delivery arrives as confirmed`]);
    const assumptionsRoot = $('pilot-assumptions'); if (assumptionsRoot) assumptionsRoot.replaceChildren(...rows.map(([label, value]) => row(label, value)));
    set('pilot-delivery', deliveryText);
    set('pilot-deadline', when ? `Reserve threshold reached about ${when} on this model's clock — not operational advice` : 'Reserve time unavailable from the current reading');
  }
  function renderPilotWorkspace(){
    if (!PILOT) return;
    const workspace = $('pilot-workspace'); if (!workspace) return;
    if (!S.pilotPrincipal) { workspace.hidden = true; return; }
    workspace.hidden = false;
    const session = $('pilot-session-label');
    if (session) session.textContent = `Signed in as ${S.pilotPrincipal.email} · tenant ${S.pilotPrincipal.tenant_id} · ${S.pilotPrincipal.role || 'member'}`;
    const exportSite = $('pilot-export'), exportAll = $('pilot-export-all');
    if (S.pilotSiteId && (S.pilotReadings || []).length) {
      exportSite.hidden = false;
      exportSite.href = `/api/pilot/sites/${encodeURIComponent(S.pilotSiteId)}/export.csv`;
      exportSite.textContent = `Export ${S.pilotSiteId} CSV`;
      exportSite.setAttribute('download', `atlasiq-${S.pilotSiteId.replace(/[^A-Za-z0-9._-]+/g,'-')}-readings.csv`);
    } else { exportSite.hidden = true; exportSite.removeAttribute('href'); }
    if ((S.pilotSites || []).length) {
      exportAll.hidden = false; exportAll.href = '/api/pilot/export.csv'; exportAll.setAttribute('download','atlasiq-all-sites-readings.csv');
    } else { exportAll.hidden = true; exportAll.removeAttribute('href'); }
    const sitesRoot = $('pilot-site-list');
    if (sitesRoot) {
      sitesRoot.replaceChildren();
      if (!S.pilotSites.length) sitesRoot.append(el('p','No pilot sites yet. Add a reading or upload a CSV to create one.','pilot-empty'));
      else S.pilotSites.forEach(site => {
        const button = el('button', `${site.site_id} (${site.reading_count})`, site.site_id === S.pilotSiteId ? 'selected' : 'secondary');
        button.type = 'button'; button.setAttribute('aria-pressed', String(site.site_id === S.pilotSiteId));
        button.addEventListener('click', () => selectPilotSite(site.site_id));
        sitesRoot.append(button);
      });
    }
    const siteInput = $('pilot-site-id');
    if (siteInput && !siteInput.value.trim() && S.pilotSiteId) siteInput.value = S.pilotSiteId;
    const readingsRoot = $('pilot-readings');
    if (readingsRoot) {
      readingsRoot.replaceChildren();
      if (!S.pilotReadings.length) readingsRoot.append(el('p', S.pilotSiteId ? `No readings for ${S.pilotSiteId}.` : 'No pilot readings yet.','pilot-empty'));
      else {
        const table = el('table'), thead = el('thead'), headRow = el('tr');
        ['Measured','Stock / L','Burn / L/h','Reserve / L','Runway / h','Source','Entered by'].forEach(text => { const th = el('th', text); th.scope = 'col'; headRow.append(th); });
        thead.append(headRow); const tbody = el('tbody');
        S.pilotReadings.slice(0, 50).forEach(reading => {
          const tr = el('tr');
          [stamp(reading.measured_at), fmt(reading.fuel_level_l), fmt(reading.burn_lph), fmt(reading.reserve_l),
           fmt(reading.runway?.hours_to_reserve), reading.source || '—', reading.actor || '—'].forEach(value => tr.append(el('td', value)));
          tbody.append(tr);
        });
        table.append(thead, tbody); readingsRoot.append(table);
      }
    }
    const auditRoot = $('pilot-audit');
    if (auditRoot) {
      auditRoot.replaceChildren();
      if (!S.pilotAudit) auditRoot.append(el('p','Audit trail unavailable.','pilot-empty'));
      else {
        const items = (S.pilotAudit.items || []).slice(0, 30), auths = (S.pilotAudit.auth_entries || []).slice(0, 10);
        if (!items.length && !auths.length) auditRoot.append(el('p','No audit events yet.','pilot-empty'));
        items.forEach(item => {
          const detail = item.detail || {};
          const div = el('div','','pilot-audit-item');
          div.append(el('strong', `${item.action} · ${stamp(item.at)}`), el('span', ` — ${item.actor}${item.entity_id ? ` · ${item.entity_id}` : ''}${detail.row_count !== undefined ? ` · rows: ${detail.row_count}` : ''}`));
          auditRoot.append(div);
        });
        if (auths.length) {
          const authStamp = value => typeof value === 'number' && Number.isFinite(value)
            ? stamp(new Date(value * 1000).toISOString()) : stamp(value);
          const div = el('div','','pilot-audit-item');
          div.append(el('strong','Recent account events'), el('span', ` — ${auths.map(entry => `${entry.event} (${authStamp(entry.at)})`).join('; ')}`));
          auditRoot.append(div);
        }
      }
    }
  }
  async function pilotLogin(email, password){
    const res = await pilotRequest('/api/pilot/login', { method:'POST', body:{ email, password } });
    const note = $('pilot-login-status');
    if (!res.ok) {
      const message = res.status === 429 ? (res.data?.error || 'Too many attempts or account locked. Try again later.') : 'Invalid email or password.';
      if (note) { note.textContent = message; note.classList.toggle('error', true); }
      return false;
    }
    S.pilotPrincipal = res.data?.principal || null;
    $('pilot-password').value = '';
    const panel = $('pilot-login-panel'); if (panel) panel.hidden = true;
    if (note) { note.textContent = ''; note.classList.remove('error'); }
    await loadPilotData();
    status('Pilot workspace loaded. Readings are user-entered and unverified; runway is deterministic arithmetic, not a prediction.');
    return true;
  }
  async function submitPilotManual(){
    hidePilotErrors();
    const payload = {
      site_id: $('pilot-site-id').value.trim(), measured_at: $('pilot-measured-at').value.trim(),
      tank_capacity_l: $('pilot-tank-capacity').value.trim(), fuel_level_l: $('pilot-fuel-level').value.trim(),
      burn_lph: $('pilot-burn-lph').value.trim(), reserve_l: $('pilot-reserve-l').value.trim(),
      next_delivery_at: $('pilot-delivery-at').value.trim(), next_delivery_l: $('pilot-delivery-l').value.trim(),
      delivery_confirmed: $('pilot-delivery-confirmed').checked
    };
    const res = await pilotRequest('/api/pilot/readings', { method:'POST', body:payload });
    if (res.status === 401) { pilotRequireLogin(); return; }
    if (res.status === 422) {
      renderPilotErrors(res.data?.error || 'Reading validation failed', res.data?.errors || []);
      setPilotEntryStatus('Reading not saved. Fix the validation errors and try again.', true);
      return;
    }
    if (!res.ok) throw new Error(res.data?.error || `Save failed (${res.status}).`);
    const savedSite = res.data?.reading?.site_id || payload.site_id;
    $('pilot-manual-form').reset(); $('pilot-site-id').value = savedSite;
    S.pilotSiteId = savedSite; hidePilotErrors();
    setPilotEntryStatus(`Reading saved for ${savedSite}. Runway updated from the latest ingested reading.`);
    await loadPilotData();
  }
  async function submitPilotCsv(fileInput){
    hidePilotErrors();
    const file = fileInput.files?.[0];
    if (!file) { setPilotEntryStatus('Choose a CSV file first.', true); return; }
    let text;
    try { text = await file.text(); } catch { throw new Error('Could not read the selected file.'); }
    const res = await pilotRequest('/api/pilot/readings/import', { method:'POST', raw:text, contentType:'text/csv' });
    if (res.status === 401) { pilotRequireLogin(); return; }
    if (res.status === 422) {
      const rows = Array.isArray(res.data?.row_errors)
        ? res.data.row_errors.map(item => `Row ${item.row}: ${(item.errors || []).join('; ')}`)
        : (res.data?.errors || [res.data?.error || 'CSV validation failed']);
      renderPilotErrors(res.data?.error || 'CSV could not be imported; no rows stored.', rows);
      setPilotEntryStatus('CSV not imported. No rows were stored; fix the row errors and try again.', true);
      return;
    }
    if (!res.ok) throw new Error(res.data?.error || `Upload failed (${res.status}).`);
    const imported = res.data?.imported ?? 0, sites = res.data?.sites || [];
    if (sites.length) { S.pilotSiteId = sites[0]; $('pilot-site-id').value = sites[0]; }
    fileInput.value = ''; hidePilotErrors();
    setPilotEntryStatus(`Imported ${imported} reading${imported === 1 ? '' : 's'} for ${sites.join(', ') || 'site'}.`);
    await loadPilotData();
  }
  function routeURL(view=S.view){const query=new URLSearchParams({scope:S.scope});if(S.scope==='mine'&&S.selectedAsset)query.set('asset',S.selectedAsset);if(view==='operations'&&S.selectedEntity)query.set('entity',S.selectedEntity);return `#${view}?${query}`;}
  function publish(){window.dispatchEvent(new CustomEvent('atlasiq:state'));}
  async function refreshNetwork(){
    try{
      const data=await api('/api/v1/operations/network');S.network=data;
      assets.splice(0,assets.length,...(data.assets||[]).map(record=>({...record,record_id:record.id,id:record.key,
        label:record.name,role:record.type==='mine'?'Scenario production dependency':'Scenario supply network',synthetic:record.simulated})));
      renderOperations();renderMap();publish();
    }catch(error){status(`Operational records unavailable: ${error.message}`,true);}
  }
  window.addEventListener('atlasiq:map-data',event=>{const data=event.detail?.collection;if(data?.type==='FeatureCollection'){S.geospatial=data;renderQueue();publish();}});
  window.AtlasIQ={state:()=>S,navigate,setScope,selectAsset,api,refreshNetwork,isPilotMode:()=>PILOT,pilotSection};
  const [initialView,initialQuery]=location.hash.slice(1).split('?');
  const initialParams=new URLSearchParams(initialQuery);S.selectedAsset=initialParams.get('asset')||'mine';S.selectedEntity=initialParams.get('entity');
  if(PILOT){
    document.documentElement.classList.add('pilot-mode');
    if(['readings','audit'].includes(initialView))S.pilotScrollTarget=initialView;
    setScope('mine');navigate('continuity',false);
    status('Checking pilot sign-in…');
    checkPilotSession().then(()=>{if(S.pilotScrollTarget){pilotSection(S.pilotScrollTarget);S.pilotScrollTarget=null;}});
  }else{
    setScope(initialParams.get('scope')||'global');navigate(initialView||'command',false);loadGeography();
    refreshNetwork().then(loadDemo).then(()=>refreshMonitor(false)).catch(error=>status(error.message,true));
  }
})();
