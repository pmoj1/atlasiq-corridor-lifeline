'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');

const ASSETS='corridor_lifeline/dashboard_assets/';
const read=name=>fs.readFileSync(ASSETS+name,'utf8');
const navSource=read('atlas-navigation.js');
const miningSource=read('mining.js');
const miningHtml=read('mining.html');
const miningCss=read('mining.css');

function memoryStorage(initial={}){
  const values=new Map(Object.entries(initial));
  return {getItem:key=>values.has(key)?values.get(key):null,setItem:(key,value)=>values.set(key,String(value)),removeItem:key=>values.delete(key),has:key=>values.has(key)};
}

// ---------------------------------------------------------------------------
// 1. Shared navigation: pilot detection and pilot-only menu contents.
// ---------------------------------------------------------------------------
function renderNavigation(options={}){
  const location={origin:'https://atlas.example',pathname:'/',search:options.search||'',hash:options.hash||'',href:'https://atlas.example/'+(options.search||'')+(options.hash||'')};
  const storage=memoryStorage(options.stored?{'atlasiq.pilotMode':'1'}:{});
  const meta=Object.hasOwn(options,'meta')?options.meta:null;
  let Nav;
  class Element{
    attachShadow(){this.shadowRoot={childNodes:[],innerHTML:'',addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[]};
      let html='';Object.defineProperty(this.shadowRoot,'innerHTML',{get:()=>html,set:v=>{html=v;this.shadowRoot.childNodes=[1];}});}
    setAttribute(){} getAttribute(){return null;} addEventListener(){}
  }
  const document={documentElement:{classList:{contains:cls=>cls==='pilot-mode'&&options.pilotClass===true}},
    querySelector:selector=>selector==='meta[name="atlasiq-pilot-mode"]'&&meta!==null?{content:meta}:null,
    addEventListener(){}};
  const window={addEventListener(){},...(options.pilotProp?{AtlasIQPilotMode:true}:{})};
  vm.runInNewContext(navSource,{HTMLElement:Element,customElements:{get:()=>undefined,define:(name,cls)=>{Nav=cls;}},location,window,document,URL,URLSearchParams,sessionStorage:storage,ResizeObserver:undefined});
  const nav=new Nav();
  nav.connectedCallback();
  return {html:nav.shadowRoot.innerHTML,storage};
}

function assertPilotNav(html){
  assert.match(html,/atlas-nav-frame pilot-nav-frame/);
  assert.match(html,/aria-label="Pilot navigation"/);
  for(const [label,href] of [['Runway','/?pilot=1#continuity?scope=mine'],['Options','/?pilot=1#resolve?scope=mine'],['Briefing','/?pilot=1#executive?scope=mine']]){
    assert.match(html,new RegExp(`href="${href.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')}"[^>]*>${label}<`));
  }
  assert.match(html,/href="\/\?pilot=0#continuity\?scope=mine"[^>]*>Exit pilot view</);
  for(const forbidden of ['/office/','/evidence-replays','/sissingue-replay','/reroute-demo','/#workflows','/#agents','Agent settings','Assessment tools','Historical replays','Sissingué replay','Rerouting demo','Workflows','Sources']){
    assert.equal(html.includes(forbidden),false,`pilot nav must not expose ${forbidden}`);
  }
}

test('pilot navigation renders only Runway, Options, Briefing and Exit pilot view',()=>{
  const {html}=renderNavigation({pilotProp:true});
  assertPilotNav(html);
});

test('pilot navigation detection honours query, hash, meta, class and session storage; pilot=0 clears it',()=>{
  for(const options of [
    {search:'?pilot=1'},
    {hash:'#continuity?scope=mine&pilot=1'},
    {meta:'on'},
    {meta:'1'},
    {meta:'true'},
    {pilotClass:true},
    {stored:true},
  ]) assertPilotNav(renderNavigation(options).html);

  // query/hash pilot=1 still wins while non-pilot session storage is empty, and
  // explicit pilot=0 disables a previously persisted pilot session.
  for(const options of [
    {search:'?pilot=0',stored:true},
    {hash:'#continuity?scope=mine&pilot=0',stored:true},
    {search:'',hash:'#continuity?scope=mine',meta:'off'},
  ]){
    const {html}=renderNavigation(options);
    assert.equal(html.includes('Exit pilot view'),false);
    assert.match(html,/atlas-nav-frame/);
  }
});

test('default navigation keeps full workspace destinations and is not pilot framed',()=>{
  const {html}=renderNavigation({});
  assert.match(html,/atlas-nav-frame/);
  assert.equal(html.includes('Pilot navigation'),false);
  assert.equal(html.includes('Exit pilot view'),false);
  for(const expected of ['/office/#overview','/office/#investigations','/office/#office','/#workflows?scope=global','/#agents?scope=global','Agent settings','Assessment tools','/evidence-replays','/sissingue-replay','/reroute-demo','Historical replays','Sissingué replay','Rerouting demo']){
    assert.equal(html.includes(expected),true,`default nav should retain ${expected}`);
  }
  const officeTag=html.match(/<a[^>]*href="\/office\/#overview"[^>]*>/)[0];
  const workflowsTag=html.match(/<a[^>]*href="\/#workflows\?scope=global"[^>]*>/)[0];
  const officeInMore=html.indexOf(workflowsTag)>html.indexOf('atlas-more');
  assert.equal(officeInMore,true);
});

// ---------------------------------------------------------------------------
// 2. Side-effect guards for modules that depend on the full workspace.
// ---------------------------------------------------------------------------
function pilotSandbox(mode){
  const calls=[];
  const hit=name=>{calls.push(name);throw new Error(`pilot mode must not call ${name}`);};
  class HTMLElement{}
  const window={AtlasIQ:{api:()=>hit('window.AtlasIQ.api'),state:()=>hit('window.AtlasIQ.state'),navigate:()=>hit('window.AtlasIQ.navigate')},
    addEventListener:()=>hit('window.addEventListener'),dispatchEvent:()=>hit('window.dispatchEvent'),
    ...(mode==='prop'?{AtlasIQPilotMode:true}:{})};
  const location={origin:'https://atlas.example',pathname:'/',search:mode==='search'?'?pilot=1':'',hash:mode==='hash'?'#continuity?scope=mine&pilot=1':'',href:'https://atlas.example/?'+mode};
  const document={documentElement:{classList:{contains:()=>false}},querySelector:()=>hit('document.querySelector'),querySelectorAll:()=>hit('document.querySelectorAll'),getElementById:()=>hit('document.getElementById'),createElement:()=>hit('document.createElement'),addEventListener:()=>hit('document.addEventListener'),readyState:'complete'};
  const sandbox={window,document,location,HTMLElement,customElements:{get:()=>undefined,define:()=>{}},URL,URLSearchParams,console,fetch:()=>hit('fetch'),
    setTimeout:()=>hit('setTimeout'),setInterval:()=>hit('setInterval'),clearTimeout:()=>hit('clearTimeout'),
    sessionStorage:memoryStorage(),localStorage:memoryStorage(),navigator:{},EventSource:undefined};
  return {sandbox,calls};
}

test('workspace, workflows, map controls and live agents return before touching DOM, API or timers in pilot mode',()=>{
  for(const file of ['workspace.js','workflows.js','map-controls.js','live-agents.js']){
    for(const mode of ['prop','search','hash']){
      const {sandbox,calls}=pilotSandbox(mode);
      vm.runInNewContext(read(file),sandbox,{filename:file});
      assert.deepEqual(calls,[],`${file} (${mode}) should be inert in pilot mode`);
      assert.equal(sandbox.window.AtlasIQPilotMode,mode==='prop'?true:undefined);
    }
  }
});

test('the vector map module is entirely skipped in pilot mode',()=>{
  const source=read('mining-map.mjs');
  const transformed=source.replace("import * as maplibre from './vendor/maplibre-gl.mjs';","const maplibre={setWorkerUrl(){globalThis.__calls.push('workerUrl');},setWorkerCount(){globalThis.__calls.push('workerCount');}};");
  assert.notEqual(transformed,source,'expected maplibre import to be replaced for vm evaluation');
  for(const mode of ['prop','search']){
    const {sandbox,calls}=pilotSandbox(mode);
    sandbox.__calls=calls;
    sandbox.globalThis=sandbox;
    vm.runInNewContext(transformed,sandbox,{filename:'mining-map.mjs'});
    assert.deepEqual(calls,[],`mining-map.mjs (${mode}) should not initialise maplibre or read the DOM`);
  }
});

// ---------------------------------------------------------------------------
// 3. Pilot detection in mining.js and pilot scenario behaviour.
// ---------------------------------------------------------------------------
const detectionSource=miningSource.slice(miningSource.indexOf('  const PILOT_STORAGE'),miningSource.indexOf('  const PILOT = detectPilotMode();'));
function throwingStorage(overrides={}){
  return {
    getItem(){throw new Error('storage read blocked');},
    setItem(){throw new Error('storage write blocked');},
    removeItem(){throw new Error('storage remove blocked');},
    ...overrides,
  };
}
function detectPilot(options={}){
  const storage=options.storage||memoryStorage(options.stored?{'atlasiq.pilotMode':'1'}:{});
  const document=options.domThrows?{querySelector(){throw new Error('dom unavailable');}}:{querySelector:selector=>selector==='meta[name="atlasiq-pilot-mode"]'?(options.meta===undefined?null:{content:options.meta}):null};
  const location={search:options.search||'',hash:options.hash||''};
  const value=vm.runInNewContext(detectionSource+'\ndetectPilotMode();',{location,document,URLSearchParams,sessionStorage:storage});
  return {value,storage};
}

test('mining.js pilot detection: flag, query, hash, meta and persistence; pilot=0 clears storage',()=>{
  assert.equal(detectPilot({}).value,false);
  assert.equal(detectPilot({meta:'off'}).value,false);
  for(const meta of ['on','1','true','TRUE']){
    const result=detectPilot({meta});
    assert.equal(result.value,true,`meta ${meta}`);
    assert.equal(result.storage.has('atlasiq.pilotMode'),false,'server flag should not write session storage');
  }
  const query=detectPilot({search:'?pilot=1'});
  assert.equal(query.value,true);
  assert.equal(query.storage.getItem('atlasiq.pilotMode'),'1');
  const hash=detectPilot({hash:'#continuity?scope=mine&pilot=1'});
  assert.equal(hash.value,true);
  assert.equal(hash.storage.getItem('atlasiq.pilotMode'),'1');
  assert.equal(detectPilot({stored:true}).value,true);
  for(const location of [{search:'?pilot=0'},{hash:'#continuity?scope=mine&pilot=0'}]){
    const result=detectPilot({...location,stored:true,meta:'on'});
    assert.equal(result.value,false);
    assert.equal(result.storage.has('atlasiq.pilotMode'),false,'pilot=0 must clear persisted pilot mode');
  }
  assert.equal(detectPilot({domThrows:true,search:'?pilot=1'}).value,true,'explicit activation survives DOM query failure');
  assert.equal(detectPilot({domThrows:true,hash:'#continuity?scope=mine&pilot=1'}).value,true);
  assert.equal(detectPilot({domThrows:true}).value,false);
});

test('pilot detection keeps explicit activation/exit and meta working when session storage throws',()=>{
  // Explicit ?pilot=1 / hash activation must not be lost when setItem throws.
  for(const location of [{search:'?pilot=1'},{hash:'#continuity?scope=mine&pilot=1'}]){
    assert.equal(detectPilot({...location,storage:throwingStorage()}).value,true);
    assert.equal(detectPilot({...location,storage:throwingStorage(),domThrows:true}).value,true);
  }
  // Explicit pilot=0 must return false even with meta=on and removeItem throwing.
  for(const location of [{search:'?pilot=0'},{hash:'#continuity?scope=mine&pilot=0'}]){
    assert.equal(detectPilot({...location,meta:'on',storage:throwingStorage()}).value,false,'explicit exit wins even if removeItem throws');
  }
  // Meta-only pilot works without usable storage; storage read failure otherwise falls back false.
  assert.equal(detectPilot({meta:'on',storage:throwingStorage()}).value,true);
  assert.equal(detectPilot({meta:'true',storage:throwingStorage()}).value,true);
  assert.equal(detectPilot({storage:throwingStorage()}).value,false);
  assert.equal(detectPilot({meta:'off',storage:throwingStorage()}).value,false);
});

const scenarioSource=miningSource.slice(miningSource.indexOf('  async function runPilotScenario(kind){'),miningSource.indexOf('  function routeURL('));
function scenarioRunner(overrides={}){
  const calls=[];
  const scenario={
    inputs:{fuel_l:1000,consumption_lph:100,reserve_l:100,delivery_hours:12,delivery_l:5000,horizon_hours:48,
      deliveries:[{hours:12,quantity_l:5000,confirmed:true}],burn_schedule:[{hours:6,consumption_lph:50}]},
    options:[{id:'option-a',overrides:{}}],
  };
  const baselineInputs=JSON.parse(JSON.stringify(scenario.inputs));
  const baselineOptions=JSON.parse(JSON.stringify(scenario.options));
  const S={assessment:{as_of:'2026-12-18T00:00:00Z'},scenario,dirty:false,poll:null,pollGeneration:0,job:{id:'old'},pilotScenarioNote:'old note',
    pilotBaselineInputs:baselineInputs,pilotBaselineOptions:baselineOptions,pilotBaselineHours:40};
  const context={
    PILOT:true,
    S,
    loadDemo:async()=>{calls.push({kind:'loadDemo'});S.pilotScenarioNote='';S.pilotBaselineInputs=JSON.parse(JSON.stringify(baselineInputs));S.pilotBaselineOptions=JSON.parse(JSON.stringify(baselineOptions));S.pilotBaselineHours=40;},
    status:(text,error)=>calls.push({kind:'status',text,error}),
    api:async(path,body)=>{calls.push({kind:'api',path,body:JSON.parse(JSON.stringify(body))});return overrides.response||{as_of:'2026-12-18T00:00:00Z',comparison:{baseline:{hours_to_reserve:30}},scenario:{inputs:JSON.parse(JSON.stringify(body.inputs)),options:JSON.parse(JSON.stringify(body.options))}};},
    baseline:()=>({hours_to_reserve:40}),
    addHoursStamp:(base,value)=>Number.isFinite(value)?`STAMP(${value})`:null,
    hours:value=>value===null?'Not reached in horizon':`${value} h`,
    fmt:value=>String(value),
    renderAssessment:data=>{calls.push({kind:'renderAssessment',data});S.assessment=data;S.scenario=data.scenario||S.scenario;},
    clearTimeout:()=>{},
    ...overrides.context,
  };
  const run=vm.runInNewContext('('+scenarioSource+')',context);
  return {run,calls,S,context,baselineInputs,baselineOptions};
}

test('pilot scenarios post to the continuity API with baseline-shifted assumptions and honest result copy',async()=>{
  const suffix='Variations apply to the saved baseline scenario one at a time \\(not cumulative\\); saved as a new assessment — not a prediction or operational instruction\\.';
  for(const delta of [12,24,48]){
    const {run,calls,S}=scenarioRunner();
    await run(`delivery+${delta}`);
    const apiCall=calls.find(call=>call.kind==='api');
    assert.equal(apiCall.path,'/api/v1/continuity/scenarios');
    assert.equal(apiCall.body.inputs.deliveries[0].hours,12+delta);
    assert.equal(apiCall.body.inputs.horizon_hours,Math.max(48,12+delta));
    assert.deepEqual(apiCall.body.options,[{id:'option-a',overrides:{}}]);
    assert.equal(S.pilotBaselineInputs.deliveries[0].hours,12,'saved baseline inputs must not be mutated');
    assert.equal(calls.filter(call=>call.kind==='renderAssessment').length,1);
    assert.match(S.pilotScenarioNote,new RegExp(`^Tanker \\+${delta} h from baseline: modelled runway 30 h \\(-10 h vs saved baseline\\) · reserve reached about STAMP\\(30\\)\\. ${suffix}$`));
    assert.match(calls.filter(call=>call.kind==='status').at(-1).text,new RegExp(`^Tanker \\+${delta} h from baseline recalculated`));
    assert.equal(S.job,null);
  }

  const burn=scenarioRunner();
  await burn.run('burn+20');
  const burnApi=burn.calls.find(call=>call.kind==='api');
  assert.equal(burnApi.path,'/api/v1/continuity/scenarios');
  assert.equal(burnApi.body.inputs.consumption_lph,120);
  assert.equal(burnApi.body.inputs.burn_schedule[0].consumption_lph,60);
  assert.match(burn.S.pilotScenarioNote,new RegExp(`^Burn \\+20% from baseline: modelled runway 30 h \\(-10 h vs saved baseline\\) · reserve reached about STAMP\\(30\\)\\. ${suffix}$`));
  assert.equal(burn.S.pilotBaselineInputs.consumption_lph,100);
  assert.equal(burn.S.pilotBaselineInputs.burn_schedule[0].consumption_lph,50);

  const reset=scenarioRunner();
  await reset.run('reset');
  assert.equal(reset.calls.some(call=>call.kind==='api'),false);
  assert.equal(reset.calls.some(call=>call.kind==='loadDemo'),true);
  assert.equal(reset.S.pilotScenarioNote,'');
  assert.match(reset.calls.find(call=>call.kind==='status').text,/Demo baseline restored/);
});

test('sequential pilot variations each apply to the saved baseline and are not cumulative',async()=>{
  const seq=scenarioRunner();
  await seq.run('delivery+12');
  await seq.run('delivery+24');
  await seq.run('delivery+48');
  const apis=seq.calls.filter(call=>call.kind==='api');
  assert.equal(apis.length,3);
  assert.deepEqual(apis.map(call=>call.body.inputs.deliveries[0].hours),[24,36,60]);
  assert.deepEqual(apis.map(call=>call.body.inputs.horizon_hours),[48,48,60]);
  assert.deepEqual(apis.map(call=>call.body.options),[[{id:'option-a',overrides:{}}],[{id:'option-a',overrides:{}}],[{id:'option-a',overrides:{}}]]);
  assert.equal(seq.S.pilotBaselineInputs.deliveries[0].hours,12,'baseline stays at original 12 h between clicks');

  const mixed=scenarioRunner();
  await mixed.run('delivery+12');
  await mixed.run('burn+20');
  const mixedApis=mixed.calls.filter(call=>call.kind==='api');
  assert.equal(mixedApis[1].body.inputs.consumption_lph,120);
  assert.equal(mixedApis[1].body.inputs.deliveries[0].hours,12,'burn variation must not inherit the delayed delivery');
  assert.match(mixed.S.pilotScenarioNote,/^Burn \+20% from baseline:/);

  const fallback=scenarioRunner();
  fallback.S.pilotBaselineInputs=null;
  fallback.S.pilotBaselineOptions=null;
  fallback.S.pilotBaselineHours=null;
  await fallback.run('delivery+12');
  const fallbackApi=fallback.calls.find(call=>call.kind==='api');
  assert.equal(fallbackApi.body.inputs.deliveries[0].hours,24);
  assert.deepEqual(fallbackApi.body.options,[{id:'option-a',overrides:{}}]);
  assert.match(fallback.S.pilotScenarioNote,/^Tanker \+12 h from baseline: modelled runway 30 h \(-10 h vs saved baseline\)/);
});

test('dirty reset is allowed while dirty variations are refused; unknown, missing and non-pilot runs stay inert',async()=>{
  const unknown=scenarioRunner();
  await assert.rejects(unknown.run('delivery+6'),/Unknown scenario variation/);
  assert.equal(unknown.calls.some(call=>call.kind==='api'),false);

  const dirty=scenarioRunner();
  dirty.S.dirty=true;
  await assert.rejects(dirty.run('burn+20'),/Save & recalculate edited assumptions before running a one-tap variation, or use Reset to demo baseline\./);
  assert.equal(dirty.calls.some(call=>call.kind==='api'),false);
  assert.equal(dirty.S.pilotScenarioNote,'old note');

  for(const assessment of [{as_of:'2026-12-18T00:00:00Z'},null]){
    const reset=scenarioRunner();
    reset.S.assessment=assessment;
    reset.S.dirty=true;
    await reset.run('reset');
    assert.equal(reset.calls.some(call=>call.kind==='api'),false);
    assert.equal(reset.calls.some(call=>call.kind==='loadDemo'),true,'reset must work before the dirty/assessment checks');
    assert.match(reset.calls.find(call=>call.kind==='status').text,/Demo baseline restored/);
  }

  const missing=scenarioRunner();
  missing.S.assessment=null;
  await assert.rejects(missing.run('burn+20'),/Load an assessment first/);
  assert.equal(missing.calls.some(call=>call.kind==='api'),false);

  const off=scenarioRunner({context:{PILOT:false}});
  await off.run('burn+20');
  assert.equal(off.calls.length,0);
  assert.equal(off.S.pilotScenarioNote,'old note');
});

// ---------------------------------------------------------------------------
// 4. Wiring and outbound copy in the workspace source.
// ---------------------------------------------------------------------------
test('mining.js pilot wiring forces mine scope, restricts views and skips network, map, monitor and jobs startup',()=>{
  const navigate=miningSource.slice(miningSource.indexOf('  function navigate(view,write=true){'),miningSource.indexOf('  function setScope('));
  assert.match(navigate,/if\(PILOT&&!\['continuity','resolve','executive'\]\.includes\(view\)\)view='continuity';/);
  assert.match(miningSource,/function setScope\(scope,fit=true\)\{if\(PILOT\)scope='mine';/);
  assert.match(navigate,/if\(view==='agents'\)\{refreshJobs\(false\);refreshHistory\(false\);\}/);
  assert.match(navigate,/if\(PILOT&&\['resolve','executive'\]\.includes\(view\)\)refreshHistory\(false\);/,'pilot resolve/executive should lazily refresh history');
  assert.match(miningSource,/function renderPilotHero\(\)\{\s*if \(!PILOT\) return;/);
  assert.match(miningSource,/function renderPilotHero\(\)\{[\s\S]*?const hero=\$\('pilot-hero'\); if \(!hero\) return;\s*hero\.hidden=false;/);

  const loadDemo=miningSource.slice(miningSource.indexOf('  async function loadDemo(){'),miningSource.indexOf('\n  function restoreRoute'));
  assert.match(loadDemo,/S\.pilotScenarioNote=''/);
  assert.match(loadDemo,/S\.pilotBaselineInputs=JSON\.parse\(JSON\.stringify\(data\.scenario\?\.inputs\|\|\{\}\)\)/);
  assert.match(loadDemo,/S\.pilotBaselineOptions=JSON\.parse\(JSON\.stringify\(data\.scenario\?\.options\|\|\[\]\)\)/);
  assert.match(loadDemo,/S\.pilotBaselineHours=data\.comparison\?\.baseline\?\.hours_to_reserve\?\?null/);
  assert.match(loadDemo,/if\(!PILOT\)\{refreshHistory\(false\);refreshJobs\(false\);\}/,'pilot loadDemo must skip both history and jobs refresh');
  assert.equal((loadDemo.match(/refreshHistory\(false\)/g)||[]).length,1);
  assert.equal((loadDemo.match(/refreshJobs\(false\)/g)||[]).length,1);

  const fuelSubmit=miningSource.slice(miningSource.indexOf("  $('fuel-form').addEventListener('submit'"),miningSource.indexOf("  $('approval-form').addEventListener('submit'"));
  assert.match(fuelSubmit,/api\('\/api\/v1\/continuity\/scenarios',\{inputs:planned,options\}\)/);
  assert.match(fuelSubmit,/S\.pilotBaselineInputs=JSON\.parse\(JSON\.stringify\(data\.scenario\?\.inputs\|\|planned\)\)/);
  assert.match(fuelSubmit,/S\.pilotBaselineOptions=JSON\.parse\(JSON\.stringify\(data\.scenario\?\.options\|\|options\)\)/);
  assert.match(fuelSubmit,/S\.pilotBaselineHours=data\.comparison\?\.baseline\?\.hours_to_reserve\?\?null/);
  assert.match(fuelSubmit,/if\(!PILOT\)refreshHistory\(false\);/,'pilot recalculation should skip history refresh');

  const startup=miningSource.slice(miningSource.indexOf('  if(PILOT){\n    document.documentElement.classList.add'));
  const pilotBranch=startup.slice(0,startup.indexOf('}else{'));
  const normalBranch=startup.slice(startup.indexOf('}else{'));
  assert.match(pilotBranch,/document\.documentElement\.classList\.add\('pilot-mode'\)/);
  assert.match(pilotBranch,/const hero=\$\('pilot-hero'\);if\(hero\)hero\.hidden=false;/);
  assert.match(pilotBranch,/setScope\('mine'\)/);
  assert.match(pilotBranch,/navigate\(\['continuity','resolve','executive'\]\.includes\(initialView\)\?initialView:'continuity',false\)/);
  assert.match(pilotBranch,/loadDemo\(\)/);
  for(const forbidden of ['refreshNetwork','loadGeography','refreshMonitor','refreshJobs','refreshHistory','refreshSources']){
    assert.equal(pilotBranch.includes(forbidden),false,`pilot startup must skip ${forbidden}`);
  }
  for(const required of ['setScope(initialParams.get(\'scope\')||\'global\')','loadGeography()','refreshNetwork()','refreshMonitor(false)']){
    assert.equal(normalBranch.includes(required),true,`normal startup should retain ${required}`);
  }
});

test('pilot login skips monitor refresh in pilot mode but retains it in the normal workspace',async()=>{
  const loginBlock=miningSource.slice(miningSource.indexOf("  $('login-form').addEventListener('submit'"),miningSource.indexOf("  $('download-assessment')"));
  async function runLogin(pilot){
    const records=[];
    const elements={'access-token':{value:'token-123'},'login-panel':{hidden:false}};
    let submit, job;
    const form={addEventListener:(event,handler)=>{assert.equal(event,'submit');submit=handler;}};
    const $=id=>id==='login-form'?form:elements[id];
    const context={PILOT:pilot,$,action:(button,work)=>{job=work;return work;},
      api:async(path,body)=>records.push({kind:'api',path,body:JSON.parse(JSON.stringify(body))}),
      loadDemo:async()=>records.push({kind:'loadDemo'}),
      refreshMonitor:flag=>records.push({kind:'refreshMonitor',flag})};
    vm.runInNewContext(loginBlock,context);
    let prevented=false;
    submit({preventDefault(){prevented=true;},submitter:null});
    await job();
    return {records,prevented,elements};
  }
  const pilot=await runLogin(true);
  assert.equal(pilot.prevented,true);
  assert.deepEqual(pilot.records,[{kind:'api',path:'/api/login',body:{token:'token-123'}},{kind:'loadDemo'}]);
  assert.equal(pilot.elements['access-token'].value,'');
  assert.equal(pilot.elements['login-panel'].hidden,true);

  const normal=await runLogin(false);
  assert.deepEqual(normal.records.map(record=>record.kind),['api','loadDemo','refreshMonitor']);
  assert.deepEqual(normal.records.at(-1),{kind:'refreshMonitor',flag:false});
});

test('pilot copy includes synthetic-data disclosure, corrected reserve copy, variation labels and honest footer',()=>{
  assert.match(miningSource,/Synthetic demonstration data/);
  assert.match(miningSource,/not a prediction or operational instruction/);
  assert.match(miningSource,/No customer data connected/);
  assert.match(miningSource,/scenario assumption, not a measured tank reading \(assessment prepared/);
  assert.match(miningSource,/Reserve threshold reached about/);
  assert.match(miningSource,/not operational advice/);
  assert.equal(miningSource.includes('Act before'),false,'reserve time must not be phrased as an instruction to act');
  assert.equal(miningHtml.includes('Act before'),false);
  assert.match(miningSource,/else if \(reserveHours === null\) \{ hoursNode\.textContent='Not reached in horizon';/,'null runway means not reached in horizon');
  assert.match(miningSource,/else \{ hoursNode\.textContent='Unavailable';/,'invalid/missing runway must be distinguished as unavailable');

  assert.match(miningHtml,/Synthetic demonstration data/);
  assert.match(miningHtml,/Not a prediction/i);
  for(const label of ['Tanker +12 h','Tanker +24 h','Tanker +48 h','Burn +20%','Reset to demo baseline']){
    assert.equal(miningHtml.includes(label),true,`missing scenario label ${label}`);
  }
  for(const phrase of ['no customers or pilots yet','Nothing is ordered, paid or dispatched']){
    assert.equal(miningHtml.includes(phrase),true,`missing footer disclosure ${phrase}`);
  }
});

// ---------------------------------------------------------------------------
// 5. Pilot hero markup and CSS hiding rules.
// ---------------------------------------------------------------------------
test('pilot hero is hidden by default and exposes required runway, timestamp and scenario controls',()=>{
  const start=miningHtml.indexOf('<section id="pilot-hero"');
  assert.notEqual(start,-1,'mining.html should contain #pilot-hero');
  const end=miningHtml.indexOf('</section>',start);
  const hero=miningHtml.slice(start,end);
  const openTag=hero.match(/^<section[^>]*>/)[0];
  assert.match(openTag,/\bhidden\b/);
  assert.match(openTag,/aria-labelledby="pilot-hero-title"/);
  for(const id of ['pilot-hours','pilot-when','pilot-assumptions','pilot-asof','pilot-stale-badge','pilot-data-badge','pilot-tank-bar','pilot-tank-fill','pilot-tank-reserve','pilot-scenario-result','pilot-delivery','pilot-deadline']){
    assert.match(hero,new RegExp(`id="${id}"`),`missing #${id}`);
  }
  const staleTag=hero.match(/<[^>]*id="pilot-stale-badge"[^>]*>/)[0];
  assert.match(staleTag,/\bhidden\b/,'stale badge should be hidden until renderPilotHero marks it stale');
  const scenarios=[...hero.matchAll(/data-pilot-scenario="([^"]+)"/g)].map(match=>match[1]);
  assert.deepEqual(scenarios,['delivery+12','delivery+24','delivery+48','burn+20','reset']);
  assert.match(hero,/Fuel runway/);
  assert.match(hero,/Modelled reserve time/);
  assert.equal(hero.includes('Decision point'),false,'reserve deadline label should be Modelled reserve time');
  assert.equal(miningHtml.includes('Decision point'),false);
  assert.match(hero,/no customers or pilots yet/);
  assert.match(hero,/Nothing is ordered, paid or dispatched/);
});

test('pilot CSS hides non-pilot views and the hidden attribute keeps the hero out of default view',()=>{
  const rules=[...miningCss.matchAll(/([^{}]+)\{([^{}]*)\}/g)];
  const hiddenByPilot=rules.filter(match=>/display\s*:\s*none\s*!important/.test(match[2])&&/html\.pilot-mode/.test(match[1])).map(match=>match[1]).join(',');
  for(const id of ['view-command','view-agents','view-workflows','view-investigations','view-intelligence','view-operations']){
    assert.match(hiddenByPilot,new RegExp(`html\\.pilot-mode\\s+#${id}\\b`),`pilot CSS should hide #${id}`);
  }
  assert.match(miningCss,/\[hidden\]\s*\{\s*display\s*:\s*none\s*!important/,'[hidden] must override .pilot-hero display:grid by default');
  assert.match(miningCss,/\.pilot-hero(?:[^{}]*)\{\s*display:grid/);
  assert.equal(/\.pilot-mode\s+\.pilot-hero[^{]*\{[^}]*display\s*:\s*none/.test(miningCss),false,'pilot mode must not hide its own hero');
});

// Exercise the hero renderer, not only its source text. Browser QA is separately
// recorded in docs/pilot-ui-continuation-qa.md.
const heroSource=miningSource.slice(miningSource.indexOf('  function addHoursStamp('),miningSource.indexOf('  async function runPilotScenario('));
function renderHero({result=12,asOf='2026-12-18T00:00:00Z',inputs={},dirty=false}={}){
  const nodes=new Map();
  const makeNode=()=>({textContent:'',hidden:false,style:{},attributes:{},children:[],
    classList:{add(){},remove(){}},setAttribute(key,value){this.attributes[key]=value;},
    append(...children){this.children.push(...children);},replaceChildren(...children){this.children=children;}});
  const $=id=>{if(!nodes.has(id))nodes.set(id,makeNode());return nodes.get(id);};
  const context={PILOT:true,$,S:{assessment:{title:'Synthetic test',mode:'synthetic',as_of:asOf},scenario:{inputs},dirty},
    baseline:()=>({hours_to_reserve:result}),fmt:value=>Number.isFinite(value)?String(value):'Unavailable',
    money:()=> 'Unavailable',stamp:value=>value||'Not recorded',hours:value=>`${value} h`,
    el:(tag,text)=>Object.assign(makeNode(),{textContent:text})};
  vm.runInNewContext(heroSource+'\nrenderPilotHero();',context);
  return {nodes,context,$};
}

test('hero distinguishes missing, null and finite runway without inventing a reserve date',()=>{
  for(const asOf of [null,'','bad-date']){
    const { $ }=renderHero({asOf});
    assert.match($('pilot-when').textContent,/timestamp missing or invalid/);
    assert.equal($('pilot-stale-badge').hidden,false);
    assert.equal($('pilot-stale-badge').textContent,'Scenario timestamp unavailable');
    assert.equal($('pilot-asof').textContent,asOf||'Not recorded');
  }
  const missing=renderHero({result:NaN});
  assert.equal(missing.$('pilot-hours').textContent,'Unavailable');
  assert.match(missing.$('pilot-when').textContent,/incomplete or invalid/);
  const noCrossing=renderHero({result:null});
  assert.equal(noCrossing.$('pilot-hours').textContent,'Not reached in horizon');
  assert.match(noCrossing.$('pilot-when').textContent,/not reached within the modelled horizon/);
  const zero=renderHero({result:0});
  assert.equal(zero.$('pilot-hours').textContent,'0');
  assert.match(zero.$('pilot-when').textContent,/08:00 AWST/);
  assert.equal(vm.runInNewContext('addHoursStamp(null, 12)',zero.context),null);
  assert.equal(vm.runInNewContext('addHoursStamp(undefined, 12)',zero.context),null);
  assert.equal(vm.runInNewContext('addHoursStamp("2026-12-18T00:00:00Z", Number.MAX_VALUE)',zero.context),null);
});

test('hero retains stale and edited badges, missing tank values never become zero readings',()=>{
  const { $ }=renderHero({inputs:{}});
  assert.equal($('pilot-tank-fill').hidden,true);
  assert.equal($('pilot-tank-reserve').hidden,true);
  assert.equal($('pilot-tank-figures').textContent,'Unavailable L stock · reserve Unavailable L');
  assert.match($('pilot-tank-bar').attributes['aria-label'],/Fuel level Unavailable litres/);
  assert.match($('pilot-capacity-legend').textContent,/bar unavailable/);
  const full=renderHero({inputs:{fuel_l:50,reserve_l:10,capacity_l:100}});
  assert.equal(full.$('pilot-tank-fill').style.width,'50%');
  assert.equal(full.$('pilot-tank-reserve').style.left,'10%');
  assert.equal(full.$('pilot-tank-fill').hidden,false);
  assert.equal(full.$('pilot-tank-reserve').hidden,false);
  const empty=renderHero({asOf:new Date().toISOString(),inputs:{fuel_l:0,reserve_l:0,capacity_l:100}});
  assert.equal(empty.$('pilot-tank-fill').hidden,false,'known zero stock is not missing');
  assert.equal(empty.$('pilot-tank-fill').style.width,'0%');
  assert.equal(empty.$('pilot-tank-figures').textContent,'0 L stock · reserve 0 L');
  assert.equal(empty.$('pilot-stale-badge').hidden,true,'fresh scenario timestamp is not stale');
  const stale=renderHero({asOf:'2000-01-01T00:00:00Z'});
  assert.equal(stale.$('pilot-stale-badge').hidden,false);
  assert.match(stale.$('pilot-stale-badge').textContent,/older than 24 h/);
  const edited=renderHero({dirty:true});
  assert.match(edited.$('pilot-stale-badge').textContent,/hero shows the previous saved calculation/);
});

test('explicit empty arrivals mean no delivery in hero and refuse tanker delay despite legacy timing',async()=>{
  const inputs={fuel_l:1000,reserve_l:100,delivery_hours:12,delivery_l:5000,deliveries:[]};
  const { $ }=renderHero({inputs});
  assert.equal($('pilot-delivery').textContent,'No delivery in this scenario');
  const runner=scenarioRunner();
  runner.S.pilotBaselineInputs=inputs;
  await assert.rejects(runner.run('delivery+12'),/no delivery timing to delay/);
  assert.equal(runner.calls.some(call=>call.kind==='api'),false);
  const legacy=renderHero({inputs:{delivery_hours:12,delivery_l:5000}});
  assert.match(legacy.$('pilot-delivery').textContent,/12 h · 5000 L · planning assumption/);
});

test('failed scenario requests preserve the saved assessment, baseline and existing result note',async()=>{
  const runner=scenarioRunner({context:{api:async()=>{throw new Error('Offline for test');}}});
  const before=JSON.stringify(runner.S);
  await assert.rejects(runner.run('burn+20'),/Offline for test/);
  assert.equal(JSON.stringify(runner.S),before);
  assert.equal(runner.calls.some(call=>call.kind==='renderAssessment'),false);
  assert.match(miningHtml,/Per-user login and fuel CSV import are not connected to this view/);
});
