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

function between(source,startMarker,endMarker){
  const start=source.indexOf(startMarker);
  assert.notEqual(start,-1,`expected source to contain ${startMarker}`);
  const end=source.indexOf(endMarker,start);
  assert.notEqual(end,-1,`expected source after ${startMarker} to contain ${endMarker}`);
  return source.slice(start,end);
}

function memoryStorage(initial={}){
  const values=new Map(Object.entries(initial));
  return {getItem:key=>values.has(key)?values.get(key):null,setItem:(key,value)=>values.set(key,String(value)),removeItem:key=>values.delete(key),has:key=>values.has(key)};
}

// ---------------------------------------------------------------------------
// Minimal DOM fakes for exercising extracted mining.js pilot functions.
// ---------------------------------------------------------------------------
function makeElement(tag='div'){
  const classes=new Set(), attrs=new Map();
  return {
    tagName:String(tag).toUpperCase(),
    textContent:'',
    className:'',
    hidden:false,
    value:'',
    checked:false,
    disabled:false,
    style:{},
    children:[],
    listeners:{},
    resetCount:0,
    classList:{
      add:(...names)=>names.forEach(name=>classes.add(name)),
      remove:(...names)=>names.forEach(name=>classes.delete(name)),
      toggle:(name,force)=>{
        if(force===undefined){ if(classes.has(name)) classes.delete(name); else classes.add(name); }
        else if(force) classes.add(name); else classes.delete(name);
      },
      contains:name=>classes.has(name),
    },
    append(...nodes){this.children.push(...nodes);},
    replaceChildren(...nodes){this.children=[...nodes];},
    setAttribute(key,value){attrs.set(key,String(value));},
    getAttribute(key){return attrs.has(key)?attrs.get(key):null;},
    hasAttribute(key){return attrs.has(key);},
    removeAttribute(key){attrs.delete(key);},
    addEventListener(type,handler){this.listeners[type]=handler;},
    reset(){this.resetCount++;},
    focus(){this.focused=true;},
    scrollIntoView(options){this.scrolled=options;},
  };
}

function fakeEl(tag,value='',cls=''){
  const node=makeElement(tag);
  if(value!==undefined&&value!==null) node.textContent=String(value);
  if(cls) node.className=cls;
  return node;
}

function textOf(node){
  if(node===null||node===undefined) return '';
  if(typeof node==='string') return node;
  return [node.textContent||'',...(node.children||[]).map(textOf)].filter(Boolean).join(' ').trim();
}

function makeDom(initial={}){
  const elements=new Map();
  const $=id=>{
    if(!elements.has(id)) elements.set(id,makeElement('div'));
    return elements.get(id);
  };
  for(const [id,spec] of Object.entries(initial)){
    const node=makeElement(spec.tag||'div');
    Object.assign(node,spec);
    elements.set(id,node);
  }
  return {$,elements};
}

const fmt=value=>Number.isFinite(value)?String(value):'Unavailable';
const stamp=value=>value?`DATE(${value})`:'Not recorded';
const addHoursStamp=(base,value)=>{
  if(!Number.isFinite(value)) return null;
  const start=new Date(base);
  if(Number.isNaN(start.getTime())) return null;
  return `HOURS(+${value})`;
};

// ---------------------------------------------------------------------------
// 1. Shared navigation: pilot detection and pilot-only menu contents.
// ---------------------------------------------------------------------------
function navigationContext(options={}){
  const location={origin:'https://atlas.example',pathname:'/',search:options.search||'',hash:options.hash||'',href:'https://atlas.example/'+(options.search||'')+(options.hash||'')};
  const storage=memoryStorage(options.stored?{'atlasiq.pilotMode':'1'}:{});
  const meta=Object.hasOwn(options,'meta')?options.meta:null;
  let Nav;
  class Element{
    constructor(){this.attrs=new Map();}
    attachShadow(){
      let html='';
      this.shadowRoot={childNodes:[],innerHTML:'',addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[]};
      Object.defineProperty(this.shadowRoot,'innerHTML',{get:()=>html,set:value=>{html=value;this.shadowRoot.childNodes=[1];}});
    }
    setAttribute(key,value){this.attrs.set(key,String(value));}
    getAttribute(key){return this.attrs.has(key)?this.attrs.get(key):null;}
    addEventListener(){}
    removeEventListener(){}
  }
  const document={
    documentElement:{classList:{contains:cls=>cls==='pilot-mode'&&options.pilotClass===true},style:{setProperty(){}}},
    querySelector:selector=>selector==='meta[name="atlasiq-pilot-mode"]'&&meta!==null?{content:meta}:null,
    getElementById:options.getElementById||(()=>null),
    addEventListener(){},
    removeEventListener(){},
  };
  const window={addEventListener(){},removeEventListener(){},...(options.pilotProp?{AtlasIQPilotMode:true}:{}),...(options.window||{})};
  const history=options.history||{replaceState(){},pushState(){}};
  vm.runInNewContext(navSource,{HTMLElement:Element,customElements:{get:()=>undefined,define:(name,cls)=>{Nav=cls;}},location,window,document,history,URL,URLSearchParams,sessionStorage:storage,ResizeObserver:undefined});
  const nav=new Nav();
  nav.connectedCallback();
  return {html:nav.shadowRoot.innerHTML,storage,nav,Nav};
}
function renderNavigation(options={}){return navigationContext(options);}

function assertPilotNav(html){
  assert.match(html,/atlas-nav-frame pilot-nav-frame/);
  assert.match(html,/aria-label="Pilot navigation"/);
  const links=[...html.matchAll(/<a[^>]*class="atlas-nav-link"[^>]*data-key="([^"]+)"[^>]*href="([^"]+)"[^>]*>([^<]+)<\/a>/g)].map(match=>({key:match[1],href:match[2],label:match[3]}));
  assert.deepEqual(links,[
    {key:'continuity',href:'/?pilot=1#continuity?scope=mine',label:'Runway'},
    {key:'readings',href:'/?pilot=1#readings?scope=mine',label:'Readings'},
    {key:'audit',href:'/?pilot=1#audit?scope=mine',label:'Audit'},
  ]);
  assert.match(html,/href="\/\?pilot=0#continuity\?scope=mine"[^>]*>Exit pilot view</);
  assert.equal(html.includes('href="/?pilot=1#resolve'),false);
  assert.equal(html.includes('href="/?pilot=1#executive'),false);
  for(const forbidden of ['Options','Briefing','/office/','/evidence-replays','/sissingue-replay','/reroute-demo','/#workflows','/#agents','/#resolve','/#executive','Agent settings','Assessment tools','Historical replays','Sissingué replay','Rerouting demo','Workflows','Sources']){
    assert.equal(html.includes(forbidden),false,`pilot nav must not expose ${forbidden}`);
  }
}

test('pilot navigation renders only Runway, Readings, Audit and Exit pilot view',()=>{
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

  for(const options of [
    {search:'?pilot=0',stored:true},
    {search:'?pilot=0',stored:true,meta:'on'},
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
  assert.equal(html.includes('href="/?pilot=1'),false);
  for(const expected of ['/office/#overview','/office/#investigations','/office/#office','/#workflows?scope=global','/#agents?scope=global','Agent settings','Assessment tools','/evidence-replays','/sissingue-replay','/reroute-demo','Historical replays','Sissingué replay','Rerouting demo']){
    assert.equal(html.includes(expected),true,`default nav should retain ${expected}`);
  }
  const workflowsTag=html.match(/<a[^>]*href="\/#workflows\?scope=global"[^>]*>/)[0];
  assert.equal(html.indexOf(workflowsTag)>html.indexOf('atlas-more'),true);
});

test('clicking Runway/Readings/Audit in pilot mode is intercepted and calls AtlasIQ.pilotSection',()=>{
  for(const view of ['continuity','readings','audit']){
    const sectionCalls=[];
    let replaced=null, focused=0, prevented=false;
    const {nav}=navigationContext({
      pilotProp:true,
      history:{replaceState:(state,title,url)=>{replaced=url;}},
      window:{AtlasIQ:{pilotSection:target=>sectionCalls.push(target)}},
      getElementById:id=>id==='main'?{focus:()=>{focused++;}}:null,
    });
    const link={href:`https://atlas.example/?pilot=1#${view}?scope=mine`,dataset:{key:view},closest(selector){return selector==='a'?this:null;}};
    const event={button:0,metaKey:false,ctrlKey:false,shiftKey:false,altKey:false,target:link,preventDefault(){prevented=true;}};
    nav.activate(event);
    assert.equal(prevented,true,`${view} click should be intercepted`);
    assert.equal(replaced,`/?pilot=1#${view}?scope=mine`);
    assert.deepEqual(sectionCalls,[view]);
    assert.equal(nav.getAttribute('active'),view);
    assert.equal(focused,1);
  }

  // Modified clicks and the Exit pilot view link are left to native navigation.
  let prevented=false;
  let replaced=false;
  const sectionCalls=[];
  const {nav}=navigationContext({
    pilotProp:true,
    history:{replaceState:()=>{replaced=true;}},
    window:{AtlasIQ:{pilotSection:target=>sectionCalls.push(target)}},
  });
  const modified={button:0,metaKey:true,ctrlKey:false,shiftKey:false,altKey:false,target:{href:'https://atlas.example/?pilot=1#readings?scope=mine',dataset:{key:'readings'},closest(selector){return selector==='a'?this:null;}},preventDefault(){prevented=true;}};
  nav.activate(modified);
  assert.equal(prevented,false);
  const exit={button:0,metaKey:false,ctrlKey:false,shiftKey:false,altKey:false,target:{href:'https://atlas.example/?pilot=0#continuity?scope=mine',dataset:{},closest(selector){return selector==='a'?this:null;}},preventDefault(){prevented=true;}};
  nav.activate(exit);
  assert.equal(prevented,false);
  assert.equal(replaced,false);
  assert.deepEqual(sectionCalls,[]);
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
  assert.match(source,/^import \* as maplibre from '\.\/vendor\/maplibre-gl\.mjs';\nconst __pilotView=\(\(\)=>\{/,'mining-map.mjs should be wrapped in an __pilotView guard');
  assert.match(source,/\nif \(!__pilotView\) \{\n/,'the whole map module should be inside the guard');
  const transformed=source.replace("import * as maplibre from './vendor/maplibre-gl.mjs';","const maplibre={setWorkerUrl(){globalThis.__calls.push('workerUrl');},setWorkerCount(){globalThis.__calls.push('workerCount');}};");
  assert.notEqual(transformed,source,'expected maplibre import to be replaced for vm evaluation');
  for(const mode of ['prop','search','hash']){
    const {sandbox,calls}=pilotSandbox(mode);
    sandbox.__calls=calls;
    sandbox.globalThis=sandbox;
    vm.runInNewContext(transformed,sandbox,{filename:'mining-map.mjs'});
    assert.deepEqual(calls,[],`mining-map.mjs (${mode}) should not initialise maplibre or read the DOM`);
  }
});

// ---------------------------------------------------------------------------
// 3. Pilot detection in mining.js.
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
  for(const location of [{search:'?pilot=1'},{hash:'#continuity?scope=mine&pilot=1'}]){
    assert.equal(detectPilot({...location,storage:throwingStorage()}).value,true);
    assert.equal(detectPilot({...location,storage:throwingStorage(),domThrows:true}).value,true);
  }
  for(const location of [{search:'?pilot=0'},{hash:'#continuity?scope=mine&pilot=0'}]){
    assert.equal(detectPilot({...location,meta:'on',storage:throwingStorage()}).value,false,'explicit exit wins even if removeItem throws');
  }
  assert.equal(detectPilot({meta:'on',storage:throwingStorage()}).value,true);
  assert.equal(detectPilot({meta:'true',storage:throwingStorage()}).value,true);
  assert.equal(detectPilot({storage:throwingStorage()}).value,false);
  assert.equal(detectPilot({meta:'off',storage:throwingStorage()}).value,false);
});

// ---------------------------------------------------------------------------
// 4. Extracted pilot functions: request, data loading and session flows.
// ---------------------------------------------------------------------------
const pilotRequestSource=between(miningSource,'async function pilotRequest(','\n  function setPilotEntryStatus(');
const formHelpersSource=between(miningSource,'function setPilotEntryStatus(','\n  function renderPilotErrors(')
  +between(miningSource,'function renderPilotErrors(','\n  function pilotShowLogin(')
  +between(miningSource,'function hidePilotErrors(','\n  async function loadPilotData(');
const loadPilotDataSource=between(miningSource,'async function loadPilotData(','\n  async function checkPilotSession(');
const checkPilotSessionSource=between(miningSource,'async function checkPilotSession(','\n  function renderPilotHero(');
const renderPilotHeroSource=between(miningSource,'function renderPilotHero(','\n  function renderPilotWorkspace(');
const renderPilotWorkspaceSource=between(miningSource,'function renderPilotWorkspace(','\n  async function pilotLogin(');
const pilotLoginSource=between(miningSource,'async function pilotLogin(','\n  async function submitPilotManual(');
const submitPilotManualSource=between(miningSource,'async function submitPilotManual(','\n  async function submitPilotCsv(');
const submitPilotCsvSource=between(miningSource,'async function submitPilotCsv(','\n  function routeURL(');

test('pilotRequest sends GET/POST/raw bodies with the right headers and never throws on HTTP errors',async()=>{
  const calls=[];
  const responses=[
    {ok:true,status:200,json:async()=>({principal:{email:'ops@example.com'}})},
    {ok:false,status:422,json:async()=>({error:'Reading validation failed',errors:['fuel_level_l required']})},
    {ok:true,status:201,json:async()=>({imported:1})},
    {ok:false,status:500,json:async()=>{throw new Error('not json');}},
  ];
  const fetch=async(url,options)=>{calls.push({url,options});return responses[calls.length-1];};
  const document={querySelector:selector=>selector==='meta[name="atlasiq-token"]'?{content:'secret-token'}:null};
  const pilotRequest=vm.runInNewContext(pilotRequestSource+'\npilotRequest',{
    fetch,document,AbortController,setTimeout:()=>1,clearTimeout:()=>{},
  });

  const session=await pilotRequest('/api/pilot/session');
  assert.deepEqual(JSON.parse(JSON.stringify(session)),{ok:true,status:200,data:{principal:{email:'ops@example.com'}}});
  assert.equal(calls[0].url,'/api/pilot/session');
  assert.equal(calls[0].options.method,'GET');
  assert.equal(calls[0].options.credentials,'same-origin');
  assert.deepEqual({...calls[0].options.headers},{});
  assert.equal(calls[0].options.body,undefined);

  const invalid=await pilotRequest('/api/pilot/readings',{method:'POST',body:{site_id:'site-a',fuel_level_l:'5000'}});
  assert.equal(invalid.ok,false);
  assert.equal(invalid.status,422);
  assert.deepEqual(JSON.parse(JSON.stringify(invalid.data)),{error:'Reading validation failed',errors:['fuel_level_l required']});
  assert.equal(calls[1].options.method,'POST');
  assert.equal(calls[1].options.credentials,'same-origin');
  assert.equal(calls[1].options.headers['Content-Type'],'application/json');
  assert.equal(calls[1].options.headers['X-AtlasIQ-Token'],'secret-token');
  assert.equal(calls[1].options.body,JSON.stringify({site_id:'site-a',fuel_level_l:'5000'}));

  const csv=await pilotRequest('/api/pilot/readings/import',{method:'POST',raw:'site_id,measured_at\nsite-a,2026-12-18T00:00:00Z',contentType:'text/csv'});
  assert.equal(csv.ok,true);
  assert.equal(calls[2].options.headers['Content-Type'],'text/csv');
  assert.equal(calls[2].options.headers['X-AtlasIQ-Token'],'secret-token');
  assert.equal(calls[2].options.body,'site_id,measured_at\nsite-a,2026-12-18T00:00:00Z');

  const failed=await pilotRequest('/api/pilot/audit');
  assert.deepEqual(JSON.parse(JSON.stringify(failed)),{ok:false,status:500,data:{}});
});

test('pilotRequest reports timeouts honestly and tolerates a missing token meta tag',async()=>{
  const fetch=async()=>{const error=new Error('aborted');error.name='AbortError';throw error;};
  const pilotRequest=vm.runInNewContext(pilotRequestSource+'\npilotRequest',{
    fetch,document:{querySelector:()=>null},AbortController,setTimeout:()=>1,clearTimeout:()=>{},
  });
  await assert.rejects(pilotRequest('/api/pilot/session'),/Request timed out\. Retry when the service is available\./);

  let seenHeaders=null;
  const okFetch=async(url,options)=>{seenHeaders=options.headers;return {ok:true,status:200,json:async()=>({})};};
  const requests=vm.runInNewContext(pilotRequestSource+'\npilotRequest',{
    fetch:okFetch,document:{querySelector:()=>null},AbortController,setTimeout:()=>1,clearTimeout:()=>{},
  });
  await requests('/api/pilot/readings',{method:'POST',body:{}});
  assert.equal(seenHeaders['X-AtlasIQ-Token'],'');
});

test('loadPilotData calls the pilot endpoints, selects the latest site, preserves selection and handles 401s',async()=>{
  function harness(handler,stateOverrides={}){
    const calls=[],renders=[];
    let logins=0;
    const S={pilotPrincipal:{email:'ops@example.com'},pilotSiteId:null,pilotSites:[],pilotRunway:null,pilotReadings:[],pilotAudit:null,...stateOverrides};
    const pilotRequest=async path=>{calls.push(path);return handler(path);};
    const context={PILOT:true,S,pilotRequest,pilotRequireLogin:()=>{logins++;},renderPilotHero:()=>renders.push('hero'),renderPilotWorkspace:()=>renders.push('workspace')};
    const loadPilotData=vm.runInNewContext(loadPilotDataSource+'\nloadPilotData',context);
    return {loadPilotData,S,calls,renders,get logins(){return logins;}};
  }
  const sites={ok:true,status:200,data:{items:[
    {site_id:'site-b',latest_measured_at:'2026-12-10T00:00:00Z',reading_count:1},
    {site_id:'site-a',latest_measured_at:'2026-12-18T00:00:00Z',reading_count:2},
  ]}};
  const runway={ok:true,status:200,data:{site_id:'site-a',measured_at:'2026-12-18T00:00:00Z',runway:{hours_to_reserve:30}}};
  const readings={ok:true,status:200,data:{items:[{id:'r1',fuel_level_l:5000}]}};
  const audit={ok:true,status:200,data:{items:[{action:'reading.create'}],auth_entries:[]}};

  const latest=harness(path=>({
    '/api/pilot/sites':sites,
    '/api/pilot/sites/site-a/runway':runway,
    '/api/pilot/readings?site_id=site-a&limit=50':readings,
    '/api/pilot/audit':audit,
  })[path]);
  await latest.loadPilotData();
  assert.deepEqual(latest.calls,['/api/pilot/sites','/api/pilot/sites/site-a/runway','/api/pilot/readings?site_id=site-a&limit=50','/api/pilot/audit']);
  assert.equal(latest.S.pilotSiteId,'site-a','site with the newest latest_measured_at should be selected');
  assert.deepEqual(JSON.parse(JSON.stringify(latest.S.pilotRunway)),runway.data);
  assert.deepEqual(JSON.parse(JSON.stringify(latest.S.pilotReadings)),readings.data.items);
  assert.deepEqual(JSON.parse(JSON.stringify(latest.S.pilotAudit)),audit.data);
  assert.deepEqual(latest.renders,['hero','workspace']);

  // Existing valid selection is preserved and the site id is URL-encoded.
  const special='site b/x';
  const encoded=encodeURIComponent(special);
  const preserved=harness(path=>({
    '/api/pilot/sites':{ok:true,status:200,data:{items:[{site_id:'site-a',latest_measured_at:'2026-12-18T00:00:00Z'},{site_id:special,latest_measured_at:'2026-12-01T00:00:00Z'}]}},
    [`/api/pilot/sites/${encoded}/runway`]:runway,
    [`/api/pilot/readings?site_id=${encoded}&limit=50`]:readings,
    '/api/pilot/audit':audit,
  })[path],{pilotSiteId:special});
  await preserved.loadPilotData();
  assert.equal(preserved.S.pilotSiteId,special);
  assert.deepEqual(preserved.calls,[ '/api/pilot/sites',`/api/pilot/sites/${encoded}/runway`,`/api/pilot/readings?site_id=${encoded}&limit=50`,'/api/pilot/audit']);

  // No sites still loads audit and renders an honest empty state.
  const empty=harness(path=>({
    '/api/pilot/sites':{ok:true,status:200,data:{items:[]}},
    '/api/pilot/audit':audit,
  })[path]);
  await empty.loadPilotData();
  assert.equal(empty.S.pilotSiteId,null);
  assert.equal(empty.S.pilotRunway,null);
  assert.deepEqual(JSON.parse(JSON.stringify(empty.S.pilotReadings)),[]);
  assert.deepEqual(empty.calls,['/api/pilot/sites','/api/pilot/audit']);
  assert.deepEqual(empty.renders,['hero','workspace']);

  // 401 at each stage shows login and stops.
  for(const failing of ['sites','runway','readings','audit']){
    const denied=harness(path=>{
      if(failing==='sites'&&path==='/api/pilot/sites') return {ok:false,status:401,data:{}};
      if(failing==='runway'&&path.endsWith('/runway')) return {ok:false,status:401,data:{}};
      if(failing==='readings'&&path.startsWith('/api/pilot/readings')) return {ok:false,status:401,data:{}};
      if(failing==='audit'&&path==='/api/pilot/audit') return {ok:false,status:401,data:{}};
      return {'/api/pilot/sites':sites,'/api/pilot/sites/site-a/runway':runway,'/api/pilot/readings?site_id=site-a&limit=50':readings,'/api/pilot/audit':audit}[path];
    });
    await denied.loadPilotData();
    assert.equal(denied.logins,1,`${failing} 401 should require login`);
    assert.deepEqual(denied.renders,[],`${failing} 401 should not render stale data`);
    if(failing==='sites') assert.deepEqual(denied.calls,['/api/pilot/sites']);
    if(failing==='audit') assert.equal(denied.calls.includes('/api/pilot/audit'),true);
  }

  // Non-401 errors surface instead of being silently replaced with demo data.
  const broken=harness(path=>path==='/api/pilot/sites'?{ok:false,status:503,data:{error:'Pilot store unavailable'}}:audit);
  await assert.rejects(broken.loadPilotData(),/Pilot store unavailable/);
  const noPrincipal=harness(()=>{throw new Error('should not fetch');});
  noPrincipal.S.pilotPrincipal=null;
  await noPrincipal.loadPilotData();
  assert.deepEqual(noPrincipal.calls,[]);
});

test('checkPilotSession only calls /api/pilot/session, shows login on failure and loads data on success',async()=>{
  function harness(response){
    const events=[],shows=[],statusCalls=[];
    const S={pilotPrincipal:null,pilotScrollTarget:null};
    const {$,elements}=makeDom({'pilot-login-panel':{hidden:false}});
    const pilotRequest=async path=>{events.push(['pilotRequest',path]);if(response instanceof Error) throw response;return response;};
    const context={
      S,$,pilotRequest,
      pilotShowLogin:(...args)=>{shows.push(args);events.push(['showLogin',...args]);},
      loadPilotData:async()=>{events.push(['loadPilotData']);},
      pilotSection:target=>{events.push(['pilotSection',target]);},
      status:(...args)=>statusCalls.push(args),
    };
    const checkPilotSession=vm.runInNewContext(checkPilotSessionSource+'\ncheckPilotSession',context);
    return {checkPilotSession,S,events,shows,statusCalls,elements};
  }

  const principal={email:'ops@example.com',tenant_id:'t1',role:'owner'};
  const ok=harness({ok:true,status:200,data:{principal}});
  ok.S.pilotScrollTarget='readings';
  await ok.checkPilotSession();
  assert.deepEqual(ok.events,[['pilotRequest','/api/pilot/session'],['loadPilotData'],['pilotSection','readings']]);
  assert.deepEqual(JSON.parse(JSON.stringify(ok.S.pilotPrincipal)),principal);
  assert.equal(ok.S.pilotScrollTarget,null);
  assert.equal(ok.elements.get('pilot-login-panel').hidden,true);
  assert.match(ok.statusCalls.at(-1)[0],/user-entered and unverified/i);
  assert.equal(Boolean(ok.statusCalls.at(-1)[1]),false);

  const unauthorized=harness({ok:false,status:401,data:{}});
  await unauthorized.checkPilotSession();
  assert.deepEqual(unauthorized.shows,[['',false]]);
  assert.deepEqual(unauthorized.events,[['pilotRequest','/api/pilot/session'],['showLogin','',false]]);
  assert.equal(unauthorized.S.pilotPrincipal,null);

  const serverError=harness({ok:false,status:503,data:{error:'Maintenance window'}});
  await serverError.checkPilotSession();
  assert.deepEqual(serverError.shows,[['Maintenance window',true]]);

  const noPrincipal=harness({ok:true,status:200,data:{}});
  await noPrincipal.checkPilotSession();
  assert.deepEqual(noPrincipal.shows,[['Pilot session unavailable.',true]]);

  const offline=harness(new Error('network down'));
  await offline.checkPilotSession();
  assert.deepEqual(offline.shows,[['Pilot sign-in unavailable: network down',true]]);
});

test('pilot init does not call demo/mining/geography endpoints and keeps the normal demo startup intact',()=>{
  // Every pilot function (request, login, data, workspace, forms) stays on /api/pilot/*.
  for(const forbidden of ['/api/mining','/api/v1/','/api/login','loadDemo(','Synthetic demonstration','Tanker +']){
    assert.equal(pilotRequestSource.includes(forbidden),false,`pilotRequest must not reference ${forbidden}`);
    assert.equal(loadPilotDataSource.includes(forbidden),false,`loadPilotData must not reference ${forbidden}`);
    assert.equal(checkPilotSessionSource.includes(forbidden),false,`checkPilotSession must not reference ${forbidden}`);
    assert.equal(renderPilotHeroSource.includes(forbidden),false,`renderPilotHero must not reference ${forbidden}`);
    assert.equal(pilotLoginSource.includes(forbidden),false,`pilotLogin must not reference ${forbidden}`);
    assert.equal(submitPilotManualSource.includes(forbidden),false,`submitPilotManual must not reference ${forbidden}`);
    assert.equal(submitPilotCsvSource.includes(forbidden),false,`submitPilotCsv must not reference ${forbidden}`);
  }
  const pilotBlock=between(miningSource,'async function pilotRequest(','\n  function routeURL(');
  for(const endpoint of [
    '/api/pilot/session','/api/pilot/sites','/api/pilot/readings','/api/pilot/audit',
    '/api/pilot/login','/api/pilot/readings/import','/api/pilot/export.csv',
  ]) assert.equal(pilotBlock.includes(endpoint),true,`pilot block should use ${endpoint}`);
  assert.match(miningSource,/pilotRequest\('\/api\/pilot\/logout',\{method:'POST',body:\{\}\}\)/,'logout listener should post to /api/pilot/logout');
  assert.equal(pilotBlock.includes('/api/mining/'),false);
  assert.equal(pilotBlock.includes('/api/v1/'),false);

  assert.match(miningSource,/if \(PILOT\) document\.documentElement\.classList\.add\('pilot-mode'\);/);
  assert.match(miningSource,/window\.AtlasIQPilotMode = PILOT;/);
  assert.match(miningSource,/window\.AtlasIQ=\{state:\(\)=>S,navigate,setScope,selectAsset,api,refreshNetwork,isPilotMode:\(\)=>PILOT,pilotSection\};/);

  const startup=miningSource.slice(miningSource.indexOf('  if(PILOT){\n    document.documentElement.classList.add'));
  const pilotBranch=startup.slice(0,startup.indexOf('}else{'));
  const normalBranch=startup.slice(startup.indexOf('}else{'));
  assert.match(pilotBranch,/document\.documentElement\.classList\.add\('pilot-mode'\)/);
  assert.match(pilotBranch,/setScope\('mine'\)/);
  assert.match(pilotBranch,/navigate\('continuity',false\)/);
  assert.match(pilotBranch,/checkPilotSession\(\)\.then/);
  assert.match(pilotBranch,/if\(\['readings','audit'\]\.includes\(initialView\)\)S\.pilotScrollTarget=initialView;/);
  for(const forbidden of ['refreshNetwork','loadGeography','refreshMonitor','refreshJobs','refreshHistory','refreshSources','loadDemo','/api/mining']){
    assert.equal(pilotBranch.includes(forbidden),false,`pilot startup must skip ${forbidden}`);
  }
  for(const required of ["setScope(initialParams.get('scope')||'global')",'loadGeography()','refreshNetwork()','.then(loadDemo)','refreshMonitor(false)']){
    assert.equal(normalBranch.includes(required),true,`normal startup should retain ${required}`);
  }

  // Direct hash targets (#readings/#audit) are remembered and scrolled after data load.
  const restoreRoute=between(miningSource,'function restoreRoute(){','\n  window.addEventListener(\'popstate\'');
  assert.match(restoreRoute,/if\(PILOT\)\{setScope\('mine'\);S\.pilotScrollTarget=\['readings','audit'\]\.includes\(view\)\?view:null;navigate\('continuity',false\);if\(S\.pilotPrincipal&&S\.pilotScrollTarget\)pilotSection\(S\.pilotScrollTarget\);return;\}/);

  const loginBlock=between(miningSource,"$('login-form').addEventListener('submit'","$('download-assessment')");
  assert.match(loginBlock,/if\(!PILOT\)refreshMonitor\(false\);/,'legacy workspace login still skips monitor when pilot branch is absent');
});

test('renderPilotHero shows an honest empty state with no synthetic demo values',()=>{
  const {$,elements}=makeDom();
  const S={pilotPrincipal:{email:'ops@example.com'},pilotSiteId:null,pilotRunway:null,pilotReadings:[],pilotSites:[],pilotAudit:null};
  const renderPilotHero=vm.runInNewContext(renderPilotHeroSource+'\nrenderPilotHero',{
    PILOT:true,S,$,el:fakeEl,fmt,stamp,addHoursStamp,
  });
  renderPilotHero();
  const hero=elements.get('pilot-hero');
  assert.equal(hero.hidden,false);
  assert.equal(elements.get('pilot-site-label').textContent,'No pilot readings yet');
  assert.equal(elements.get('pilot-data-badge').textContent,'Prototype · no readings yet');
  assert.equal(elements.get('pilot-hours').textContent,'—');
  assert.equal(elements.get('pilot-hours').classList.contains('text-small'),true);
  assert.match(elements.get('pilot-when').textContent,/Add a manual reading or upload a CSV/);
  assert.equal(elements.get('pilot-stale-badge').hidden,true);
  assert.equal(elements.get('pilot-asof').textContent,'—');
  assert.equal(elements.get('pilot-imported-note').textContent,'');
  assert.equal(elements.get('pilot-tank-figures').textContent,'—');
  assert.equal(elements.get('pilot-tank-fill').style.width,'0%');
  assert.equal(elements.get('pilot-tank-reserve').hidden,true);
  assert.equal(elements.get('pilot-reserve-legend').textContent,'Reserve line: —');
  assert.equal(elements.get('pilot-capacity-legend').textContent,'Tank capacity: —');
  assert.equal(elements.get('pilot-delivery').textContent,'—');
  assert.equal(elements.get('pilot-deadline').textContent,'—');
  assert.equal(elements.get('shell-health').textContent,'Prototype · pilot workspace');
  assert.match(elements.get('footer-source').textContent,/pilot-entered, unverified/);
  const rows=elements.get('pilot-assumptions').children;
  assert.equal(rows.length,1);
  assert.equal(rows[0].children[0].textContent,'Next step');
  assert.match(rows[0].children[1].textContent,/No synthetic demo values are substituted/);
  assert.doesNotMatch(textOf(elements.get('pilot-assumptions')),/5000|1000|Runway incl|Current stock|Synthetic demonstration/);
});

test('renderPilotHero renders pilot-entered runway, assumptions, tank bar, stale badge and honest labels',()=>{
  const {$,elements}=makeDom();
  const S={
    pilotPrincipal:{email:'ops@example.com'},pilotSiteId:'site-a',pilotSites:[],pilotAudit:null,
    pilotReadings:[
      {id:'other',tank_capacity_l:1},
      {id:'r1',tank_capacity_l:10000,next_delivery_at:'2026-12-20T00:00:00.000Z',next_delivery_l:3000,delivery_confirmed:true},
    ],
    pilotRunway:{
      site_id:'site-a',measured_at:'2026-12-18T00:00:00.000Z',imported_at:'2026-12-18T01:00:00.000Z',
      measured_by:'ops@example.com',source:'manual',stale:true,reading_id:'r1',
      runway:{
        hours_to_reserve:36,hours_to_empty:60,hours_to_reserve_with_confirmed_delivery:48,already_below_reserve:false,
        assumptions:{fuel_level_l:5000,burn_lph:100,reserve_l:1000},
      },
    },
  };
  const renderPilotHero=vm.runInNewContext(renderPilotHeroSource+'\nrenderPilotHero',{
    PILOT:true,S,$,el:fakeEl,fmt,stamp,addHoursStamp,
  });
  renderPilotHero();
  assert.equal(elements.get('pilot-hero').hidden,false);
  assert.equal(elements.get('pilot-site-label').textContent,'site-a · Pilot workspace');
  assert.equal(elements.get('pilot-data-badge').textContent,'Prototype · pilot-entered reading (unverified)');
  assert.equal(elements.get('pilot-hours').textContent,'36');
  assert.equal(elements.get('pilot-hours').classList.contains('text-small'),false);
  assert.equal(elements.get('pilot-when').textContent,"Minimum reserve reached about HOURS(+36) on this model's clock (from the reading measured DATE(2026-12-18T00:00:00.000Z))");
  assert.equal(elements.get('pilot-stale-badge').hidden,false);
  assert.equal(elements.get('pilot-stale-badge').textContent,'Reading older than 24 h — add a current reading');
  assert.equal(elements.get('pilot-asof').textContent,'DATE(2026-12-18T00:00:00.000Z)');
  assert.equal(elements.get('pilot-imported-note').textContent,'Imported DATE(2026-12-18T01:00:00.000Z) by ops@example.com (manual).');

  // Tank bar uses the matching reading (r1), not the first reading.
  assert.equal(elements.get('pilot-tank-fill').style.width,'50%');
  assert.equal(elements.get('pilot-tank-reserve').style.left,'10%');
  assert.equal(elements.get('pilot-tank-reserve').hidden,false);
  assert.equal(elements.get('pilot-tank-figures').textContent,'5000 L stock · reserve 1000 L');
  assert.equal(elements.get('pilot-reserve-legend').textContent,'Reserve line: 1000 L');
  assert.equal(elements.get('pilot-capacity-legend').textContent,'Tank capacity: 10000 L');
  assert.match(elements.get('pilot-tank-bar').getAttribute('aria-label'),/Fuel level 5000 litres against capacity 10000 litres; reserve line 1000 litres/);
  assert.equal(elements.get('pilot-delivery').textContent,'DATE(2026-12-20T00:00:00.000Z) · 3000 L · confirmed in reading (unverified)');
  assert.match(elements.get('pilot-deadline').textContent,/not operational advice/);

  const rows=elements.get('pilot-assumptions').children.map(wrap=>({label:wrap.children[0].textContent,value:wrap.children[1].textContent}));
  assert.deepEqual(rows.map(row=>row.label),[
    'Current stock','Burn rate','Minimum reserve','Tank capacity','Next planned delivery','Physical empty','Data source','Runway incl. confirmed delivery',
  ]);
  const byLabel=label=>rows.find(row=>row.label===label).value;
  assert.match(byLabel('Current stock'),/5000 L — measured DATE\(2026-12-18T00:00:00\.000Z\) by ops@example\.com; user-entered reading, not independently verified/);
  assert.equal(byLabel('Burn rate'),'100 L/h — stated reading assumption');
  assert.equal(byLabel('Minimum reserve'),'1000 L — advisory threshold in this reading');
  assert.equal(byLabel('Tank capacity'),'10000 L');
  assert.equal(byLabel('Next planned delivery'),'DATE(2026-12-20T00:00:00.000Z) · 3000 L · confirmed in reading (unverified)');
  assert.equal(byLabel('Physical empty'),'60 h to zero fuel (model arithmetic)');
  assert.equal(byLabel('Data source'),'manual · reading r1 · older than 24 h');
  assert.equal(byLabel('Runway incl. confirmed delivery'),'48 h — assumes the stated delivery arrives as confirmed');
});

test('renderPilotHero handles reserve-edge cases, missing capacity, unconfirmed deliveries and non-pilot/unauth states',()=>{
  function runHero(runway,readings=[],principal={email:'ops@example.com'}){
    const {$,elements}=makeDom();
    const S={pilotPrincipal:principal,pilotSiteId:'site-a',pilotRunway:runway,pilotReadings:readings,pilotSites:[],pilotAudit:null};
    const renderPilotHero=vm.runInNewContext(renderPilotHeroSource+'\nrenderPilotHero',{PILOT:true,S,$,el:fakeEl,fmt,stamp,addHoursStamp});
    renderPilotHero();
    return {elements,S};
  }
  const baseRunway=(overrides={},runOverrides={})=>({
    site_id:'site-a',measured_at:'2026-12-18T00:00:00.000Z',imported_at:'2026-12-18T01:00:00.000Z',
    measured_by:'ops@example.com',source:'manual',stale:false,reading_id:'r1',
    runway:{hours_to_reserve:36,hours_to_empty:60,already_below_reserve:false,assumptions:{fuel_level_l:5000,burn_lph:100,reserve_l:1000},...runOverrides},
    ...overrides,
  });

  const below=runHero(baseRunway({}, {hours_to_reserve:0,already_below_reserve:true}));
  assert.match(below.elements.get('pilot-when').textContent,/already at or below the minimum reserve/);
  assert.equal(below.elements.get('pilot-hours').textContent,'0');

  const notReached=runHero(baseRunway({}, {hours_to_reserve:null}));
  assert.equal(notReached.elements.get('pilot-hours').textContent,'Not reached in horizon');
  assert.equal(notReached.elements.get('pilot-hours').classList.contains('text-small'),true);
  assert.match(notReached.elements.get('pilot-when').textContent,/Reserve threshold not reached within the modelled horizon/);
  assert.equal(notReached.elements.get('pilot-deadline').textContent,'Reserve time unavailable from the current reading');

  const invalid=runHero(baseRunway({}, {hours_to_reserve:undefined}));
  assert.equal(invalid.elements.get('pilot-hours').textContent,'Unavailable');
  assert.match(invalid.elements.get('pilot-when').textContent,/Runway unavailable/);

  const staleFalse=runHero(baseRunway(),[{id:'r1',tank_capacity_l:0,next_delivery_at:'2026-12-20T00:00:00.000Z',next_delivery_l:3000,delivery_confirmed:false}]);
  assert.equal(staleFalse.elements.get('pilot-stale-badge').hidden,true);
  assert.equal(staleFalse.elements.get('pilot-capacity-legend').textContent,'Tank capacity: not specified — bar scaled to current stock');
  assert.equal(staleFalse.elements.get('pilot-tank-fill').style.width,'100%');
  assert.equal(staleFalse.elements.get('pilot-tank-reserve').style.left,'20%');
  assert.match(staleFalse.elements.get('pilot-delivery').textContent,/unconfirmed — not counted/);
  const labels=staleFalse.elements.get('pilot-assumptions').children.map(wrap=>wrap.children[0].textContent);
  assert.equal(labels.includes('Runway incl. confirmed delivery'),false);

  const noDelivery=runHero(baseRunway({}, {hours_to_reserve:36,assumptions:{fuel_level_l:5000,burn_lph:100,reserve_l:0}}),[{id:'r1',tank_capacity_l:10000}]);
  assert.equal(noDelivery.elements.get('pilot-tank-reserve').hidden,true);
  assert.match(noDelivery.elements.get('pilot-reserve-legend').textContent,/\(no reserve buffer set\)/);
  assert.equal(noDelivery.elements.get('pilot-delivery').textContent,'No delivery in this reading');

  const loggedOut=runHero(baseRunway(),[],null);
  assert.equal(loggedOut.elements.get('pilot-hero').hidden,true);

  // Non-pilot mode leaves the markup untouched.
  const {$,elements}=makeDom();
  elements.set('pilot-hero',makeElement('section'));
  elements.set('pilot-site-label',makeElement('p'));
  elements.get('pilot-hero').hidden=true;
  const renderPilotHero=vm.runInNewContext(renderPilotHeroSource+'\nrenderPilotHero',{PILOT:false,S:{},$,el:fakeEl,fmt,stamp,addHoursStamp});
  renderPilotHero();
  assert.equal(elements.get('pilot-hero').hidden,true);
  assert.equal(elements.get('pilot-site-label').textContent,'');
});

test('renderPilotWorkspace shows session, exports, site buttons, readings table and audit items',()=>{
  const {$,elements}=makeDom();
  const siteClicks=[];
  const S={
    pilotPrincipal:{email:'ops@example.com',tenant_id:'tenant-7',role:'analyst'},
    pilotSites:[{site_id:'site-a',reading_count:3},{site_id:'site-b',reading_count:1}],
    pilotSiteId:'site-a',
    pilotReadings:[{measured_at:'2026-12-18T00:00:00Z',fuel_level_l:5000,burn_lph:100,reserve_l:1000,runway:{hours_to_reserve:36},source:'manual',actor:'ops@example.com'}],
    pilotAudit:{
      items:[{action:'reading.create',at:'2026-12-18T01:00:00Z',actor:'ops@example.com',entity_id:'r1',detail:{row_count:1}}],
      auth_entries:[{event:'login.success',at:'2026-12-18T00:30:00Z'}],
    },
  };
  const context={PILOT:true,S,$,el:fakeEl,fmt,stamp,selectPilotSite:id=>siteClicks.push(id)};
  const renderPilotWorkspace=vm.runInNewContext(renderPilotWorkspaceSource+'\nrenderPilotWorkspace',context);
  renderPilotWorkspace();

  assert.equal(elements.get('pilot-workspace').hidden,false);
  assert.equal(elements.get('pilot-session-label').textContent,'Signed in as ops@example.com · tenant tenant-7 · analyst');
  const exportSite=elements.get('pilot-export');
  assert.equal(exportSite.hidden,false);
  assert.equal(exportSite.href,'/api/pilot/sites/site-a/export.csv');
  assert.equal(exportSite.getAttribute('download'),'atlasiq-site-a-readings.csv');
  const exportAll=elements.get('pilot-export-all');
  assert.equal(exportAll.hidden,false);
  assert.equal(exportAll.href,'/api/pilot/export.csv');
  assert.equal(exportAll.getAttribute('download'),'atlasiq-all-sites-readings.csv');

  const siteButtons=elements.get('pilot-site-list').children;
  assert.equal(siteButtons.length,2);
  assert.equal(siteButtons[0].textContent,'site-a (3)');
  assert.equal(siteButtons[0].className,'selected');
  assert.equal(siteButtons[0].getAttribute('aria-pressed'),'true');
  assert.equal(siteButtons[1].textContent,'site-b (1)');
  assert.equal(siteButtons[1].getAttribute('aria-pressed'),'false');
  siteButtons[1].listeners.click();
  assert.deepEqual(siteClicks,['site-b']);

  const table=elements.get('pilot-readings').children[0];
  assert.equal(table.children[0].children[0].children.length,7);
  const cells=table.children[1].children[0].children.map(cell=>cell.textContent);
  assert.deepEqual(cells,['DATE(2026-12-18T00:00:00Z)','5000','100','1000','36','manual','ops@example.com']);

  const audit=elements.get('pilot-audit').children;
  assert.equal(audit.length,2);
  assert.match(textOf(audit[0]),/reading\.create · DATE\(2026-12-18T01:00:00Z\) — ops@example\.com · r1 · rows: 1/);
  assert.match(textOf(audit[1]),/Recent account events — login\.success \(DATE\(2026-12-18T00:30:00Z\)\)/);

  // Empty state hides export controls and shows honest empty copy.
  const empty=makeDom();
  const emptyS={pilotPrincipal:S.pilotPrincipal,pilotSites:[],pilotSiteId:null,pilotReadings:[],pilotAudit:null};
  const renderEmpty=vm.runInNewContext(renderPilotWorkspaceSource+'\nrenderPilotWorkspace',{PILOT:true,S:emptyS,$:empty.$,el:fakeEl,fmt,stamp,selectPilotSite:()=>{}});
  renderEmpty();
  assert.equal(empty.elements.get('pilot-export').hidden,true);
  assert.equal(empty.elements.get('pilot-export').hasAttribute('href'),false);
  assert.equal(empty.elements.get('pilot-export-all').hidden,true);
  assert.equal(empty.elements.get('pilot-export-all').hasAttribute('href'),false);
  assert.match(textOf(empty.elements.get('pilot-site-list')),/No pilot sites yet/);
  assert.match(textOf(empty.elements.get('pilot-readings')),/No pilot readings yet/);
  assert.match(textOf(empty.elements.get('pilot-audit')),/Audit trail unavailable/);

  // Unauthenticated hides the workspace.
  emptyS.pilotPrincipal=null;
  renderEmpty();
  assert.equal(empty.elements.get('pilot-workspace').hidden,true);
});

test('pilot login success, invalid credentials and rate-limit messages transition state correctly',async()=>{
  function harness(response){
    let loaded=0;
    const statusCalls=[];
    const {$,elements}=makeDom({
      'pilot-login-status':{textContent:'old error'},
      'pilot-password':{value:'secret-password-123'},
      'pilot-login-panel':{hidden:false},
    });
    const S={pilotPrincipal:null};
    const pilotRequest=async(path,options)=>{harness.last={path,options};return response;};
    const pilotLogin=vm.runInNewContext(pilotLoginSource+'\npilotLogin',{
      $,S,pilotRequest,loadPilotData:async()=>{loaded++;},status:(...args)=>statusCalls.push(args),
    });
    elements.get('pilot-login-status').classList.add('error');
    return {pilotLogin,S,elements,statusCalls,get loaded(){return loaded;}};
  }

  const principal={email:'ops@example.com',tenant_id:'t1',role:'owner'};
  const ok=harness({ok:true,status:200,data:{principal}});
  const result=await ok.pilotLogin('ops@example.com','secret-password-123');
  assert.equal(result,true);
  assert.deepEqual(JSON.parse(JSON.stringify(harness.last)),{path:'/api/pilot/login',options:{method:'POST',body:{email:'ops@example.com',password:'secret-password-123'}}});
  assert.deepEqual(JSON.parse(JSON.stringify(ok.S.pilotPrincipal)),principal);
  assert.equal(ok.elements.get('pilot-password').value,'');
  assert.equal(ok.elements.get('pilot-login-panel').hidden,true);
  assert.equal(ok.elements.get('pilot-login-status').textContent,'');
  assert.equal(ok.elements.get('pilot-login-status').classList.contains('error'),false);
  assert.equal(ok.loaded,1);
  assert.match(ok.statusCalls.at(-1)[0],/user-entered and unverified/i);

  const invalid=harness({ok:false,status:401,data:{}});
  assert.equal(await invalid.pilotLogin('ops@example.com','wrong-password'),false);
  assert.equal(invalid.elements.get('pilot-login-status').textContent,'Invalid email or password.');
  assert.equal(invalid.elements.get('pilot-login-status').classList.contains('error'),true);
  assert.equal(invalid.S.pilotPrincipal,null);
  assert.equal(invalid.loaded,0);
  assert.equal(invalid.elements.get('pilot-password').value,'secret-password-123');

  const limited=harness({ok:false,status:429,data:{error:'Too many attempts. Try again in 60 seconds.'}});
  assert.equal(await limited.pilotLogin('ops@example.com','wrong-password'),false);
  assert.equal(limited.elements.get('pilot-login-status').textContent,'Too many attempts. Try again in 60 seconds.');
  assert.equal(limited.elements.get('pilot-login-status').classList.contains('error'),true);
  assert.equal(limited.loaded,0);

  const limitedDefault=harness({ok:false,status:429,data:{}});
  assert.equal(await limitedDefault.pilotLogin('ops@example.com','wrong-password'),false);
  assert.match(limitedDefault.elements.get('pilot-login-status').textContent,/Too many attempts or account locked\. Try again later\./);
});

test('pilotShowLogin / pilotRequireLogin clear principal and switch panels with status messages',()=>{
  const {$,elements}=makeDom({
    'pilot-hero':{hidden:false},
    'pilot-workspace':{hidden:false},
    'pilot-login-panel':{hidden:true},
    'pilot-login-status':{textContent:'old'},
  });
  elements.get('pilot-login-status').classList.add('error');
  const statusCalls=[];
  const S={pilotPrincipal:{email:'ops@example.com'}};
  const source=between(miningSource,'function pilotShowLogin(','\n  function selectPilotSite(');
  const functions=vm.runInNewContext(source+'\n({pilotShowLogin,pilotRequireLogin})',{
    S,$,status:(...args)=>statusCalls.push(args),
  });
  functions.pilotShowLogin('Signed out.');
  assert.equal(S.pilotPrincipal,null);
  assert.equal(elements.get('pilot-hero').hidden,true);
  assert.equal(elements.get('pilot-workspace').hidden,true);
  assert.equal(elements.get('pilot-login-panel').hidden,false);
  assert.equal(elements.get('pilot-login-status').textContent,'Signed out.');
  assert.equal(elements.get('pilot-login-status').classList.contains('error'),false);
  assert.deepEqual(statusCalls.at(-1),['Signed out.',false]);

  S.pilotPrincipal={email:'ops@example.com'};
  functions.pilotShowLogin();
  assert.equal(elements.get('pilot-login-status').textContent,'');
  assert.deepEqual(statusCalls.at(-1),['Sign in with your pilot account to continue.',false]);

  functions.pilotShowLogin('Bad credentials',true);
  assert.equal(elements.get('pilot-login-status').classList.contains('error'),true);
  assert.deepEqual(statusCalls.at(-1),['Bad credentials',true]);

  S.pilotPrincipal={email:'ops@example.com'};
  functions.pilotRequireLogin();
  assert.equal(S.pilotPrincipal,null);
  assert.equal(elements.get('pilot-login-status').textContent,'Your session has ended. Sign in again.');
  assert.equal(elements.get('pilot-login-status').classList.contains('error'),true);
  assert.deepEqual(statusCalls.at(-1),['Your session has ended. Sign in again.',true]);
});

test('submitPilotManual posts the exact reading payload, resets on success and renders 422 errors in #pilot-row-errors',async()=>{
  function harness(response){
    const calls=[];
    const requests=[];
    let loaded=0,logins=0;
    const {$,elements}=makeDom({
      'pilot-site-id':{value:' site-a '},
      'pilot-measured-at':{value:' 2026-12-19T06:00:00+08:00 '},
      'pilot-tank-capacity':{value:' 10000 '},
      'pilot-fuel-level':{value:' 5000 '},
      'pilot-burn-lph':{value:' 100 '},
      'pilot-reserve-l':{value:' 1000 '},
      'pilot-delivery-at':{value:' 2026-12-20T14:00:00+08:00 '},
      'pilot-delivery-l':{value:' 3000 '},
      'pilot-delivery-confirmed':{checked:true},
      'pilot-manual-form':{tag:'form'},
    });
    const S={pilotPrincipal:{email:'ops@example.com'},pilotSiteId:null};
    const pilotRequest=async(path,options)=>{requests.push({path,options});if(response instanceof Error) throw response;return response;};
    const source=formHelpersSource+submitPilotManualSource+'\n({submitPilotManual,hidePilotErrors,renderPilotErrors})';
    const functions=vm.runInNewContext(source,{
      $,el:fakeEl,S,pilotRequest,
      pilotRequireLogin:()=>{logins++;},
      loadPilotData:async()=>{loaded++;},
      status:(...args)=>calls.push(args),
    });
    return {submitPilotManual:functions.submitPilotManual,elements,requests,S,calls,get loaded(){return loaded;},get logins(){return logins;}};
  }

  const ok=harness({ok:true,status:201,data:{reading:{site_id:'site-a'}}});
  await ok.submitPilotManual();
  assert.equal(ok.requests.length,1);
  assert.equal(ok.requests[0].path,'/api/pilot/readings');
  assert.deepEqual(JSON.parse(JSON.stringify(ok.requests[0].options)),{method:'POST',body:{
    site_id:'site-a',measured_at:'2026-12-19T06:00:00+08:00',tank_capacity_l:'10000',fuel_level_l:'5000',
    burn_lph:'100',reserve_l:'1000',next_delivery_at:'2026-12-20T14:00:00+08:00',next_delivery_l:'3000',
    delivery_confirmed:true,
  }});
  assert.equal(ok.elements.get('pilot-manual-form').resetCount,1);
  assert.equal(ok.elements.get('pilot-site-id').value,'site-a');
  assert.equal(ok.S.pilotSiteId,'site-a');
  assert.equal(ok.loaded,1);
  assert.equal(ok.elements.get('pilot-row-errors').hidden,true);
  assert.deepEqual(ok.elements.get('pilot-row-errors').children,[]);
  assert.match(ok.elements.get('pilot-entry-status').textContent,/Reading saved for site-a\./);
  assert.equal(ok.elements.get('pilot-entry-status').classList.contains('error'),false);

  const invalid=harness({ok:false,status:422,data:{error:'Reading validation failed',errors:['fuel_level_l: must be >= 0','burn_lph: required']}});
  await invalid.submitPilotManual();
  assert.equal(invalid.loaded,0);
  assert.equal(invalid.elements.get('pilot-manual-form').resetCount,0);
  assert.equal(invalid.elements.get('pilot-row-errors').hidden,false);
  const errorChildren=invalid.elements.get('pilot-row-errors').children;
  assert.equal(errorChildren.length,2);
  assert.equal(errorChildren[0].tagName,'STRONG');
  assert.equal(errorChildren[0].textContent,'Reading validation failed');
  assert.equal(errorChildren[1].tagName,'UL');
  assert.deepEqual(errorChildren[1].children.map(li=>li.textContent),['fuel_level_l: must be >= 0','burn_lph: required']);
  assert.equal(invalid.elements.get('pilot-entry-status').textContent,'Reading not saved. Fix the validation errors and try again.');
  assert.equal(invalid.elements.get('pilot-entry-status').classList.contains('error'),true);

  const unauthorized=harness({ok:false,status:401,data:{}});
  await unauthorized.submitPilotManual();
  assert.equal(unauthorized.logins,1);
  assert.equal(unauthorized.loaded,0);
  assert.equal(unauthorized.elements.get('pilot-manual-form').resetCount,0);

  const failed=harness({ok:false,status:500,data:{}});
  await assert.rejects(failed.submitPilotManual(),/Save failed \(500\)\./);
  assert.equal(failed.loaded,0);
});

test('submitPilotCsv uploads raw CSV text, renders Row N errors on 422 and selects the first imported site',async()=>{
  function harness(response,file={text:async()=>'site_id,measured_at\nsite-b,2026-12-18T00:00:00Z',value:'C:\\fakepath\\readings.csv'}){
    const calls=[];
    const requests=[];
    let loaded=0,logins=0;
    const {$,elements}=makeDom({'pilot-site-id':{value:''}});
    const fileInput={files:file?[file]:[],value:file?file.value:''};
    const S={pilotPrincipal:{email:'ops@example.com'},pilotSiteId:null};
    const pilotRequest=async(path,options)=>{requests.push({path,options});if(response instanceof Error) throw response;return response;};
    const source=formHelpersSource+submitPilotCsvSource+'\n({submitPilotCsv,hidePilotErrors,renderPilotErrors})';
    const functions=vm.runInNewContext(source,{
      $,el:fakeEl,S,pilotRequest,
      pilotRequireLogin:()=>{logins++;},
      loadPilotData:async()=>{loaded++;},
      status:(...args)=>calls.push(args),
    });
    return {submitPilotCsv:functions.submitPilotCsv,fileInput,elements,requests,S,calls,get loaded(){return loaded;},get logins(){return logins;}};
  }

  const ok=harness({ok:true,status:201,data:{imported:2,sites:['site-b','site-c']}});
  await ok.submitPilotCsv(ok.fileInput);
  assert.equal(ok.requests.length,1);
  assert.equal(ok.requests[0].path,'/api/pilot/readings/import');
  assert.deepEqual(JSON.parse(JSON.stringify(ok.requests[0].options)),{
    method:'POST',raw:'site_id,measured_at\nsite-b,2026-12-18T00:00:00Z',contentType:'text/csv',
  });
  assert.equal(ok.S.pilotSiteId,'site-b');
  assert.equal(ok.elements.get('pilot-site-id').value,'site-b');
  assert.equal(ok.fileInput.value,'');
  assert.equal(ok.loaded,1);
  assert.equal(ok.elements.get('pilot-row-errors').hidden,true);
  assert.equal(ok.elements.get('pilot-entry-status').textContent,'Imported 2 readings for site-b, site-c.');
  assert.equal(ok.elements.get('pilot-entry-status').classList.contains('error'),false);

  const single=harness({ok:true,status:201,data:{imported:1,sites:['site-a']}});
  await single.submitPilotCsv(single.fileInput);
  assert.equal(single.elements.get('pilot-entry-status').textContent,'Imported 1 reading for site-a.');

  const missing=harness({ok:true,status:201,data:{}},null);
  await missing.submitPilotCsv(missing.fileInput);
  assert.equal(missing.requests.length,0);
  assert.equal(missing.loaded,0);
  assert.equal(missing.elements.get('pilot-entry-status').textContent,'Choose a CSV file first.');
  assert.equal(missing.elements.get('pilot-entry-status').classList.contains('error'),true);

  const invalid=harness({ok:false,status:422,data:{
    error:'CSV could not be imported; no rows stored.',
    row_errors:[{row:2,errors:['fuel_level_l invalid','burn_lph required']},{row:4,errors:['measured_at invalid']}],
  }});
  await invalid.submitPilotCsv(invalid.fileInput);
  assert.equal(invalid.loaded,0);
  assert.equal(invalid.fileInput.value,'C:\\fakepath\\readings.csv');
  assert.equal(invalid.elements.get('pilot-row-errors').hidden,false);
  const errorChildren=invalid.elements.get('pilot-row-errors').children;
  assert.equal(errorChildren[0].textContent,'CSV could not be imported; no rows stored.');
  assert.deepEqual(errorChildren[1].children.map(li=>li.textContent),[
    'Row 2: fuel_level_l invalid; burn_lph required',
    'Row 4: measured_at invalid',
  ]);
  assert.equal(invalid.elements.get('pilot-entry-status').textContent,'CSV not imported. No rows were stored; fix the row errors and try again.');
  assert.equal(invalid.elements.get('pilot-entry-status').classList.contains('error'),true);

  const fallbackErrors=harness({ok:false,status:422,data:{errors:['CSV header missing']}});
  await fallbackErrors.submitPilotCsv(fallbackErrors.fileInput);
  assert.deepEqual(fallbackErrors.elements.get('pilot-row-errors').children[1].children.map(li=>li.textContent),['CSV header missing']);

  const unauthorized=harness({ok:false,status:401,data:{}});
  await unauthorized.submitPilotCsv(unauthorized.fileInput);
  assert.equal(unauthorized.logins,1);
  assert.equal(unauthorized.loaded,0);

  const unreadable=harness({ok:true,status:201,data:{}},{text:async()=>{throw new Error('disk');},value:'x.csv'});
  await assert.rejects(unreadable.submitPilotCsv(unreadable.fileInput),/Could not read the selected file\./);
  assert.equal(unreadable.requests.length,0);

  const failed=harness({ok:false,status:500,data:{}},{text:async()=>'a,b',value:'x.csv'});
  await assert.rejects(failed.submitPilotCsv(failed.fileInput),/Upload failed \(500\)\./);
});

test('logout posts an empty JSON body, clears pilot state and returns to the login panel',async()=>{
  const logoutListener=between(miningSource,"$('pilot-logout')?.addEventListener","$('pilot-refresh')?.addEventListener");
  async function runLogout({reject=false}={}){
    let handler=null;
    const calls={requests:[],renders:[],login:[]};
    const S={pilotPrincipal:{email:'ops@example.com'},pilotSites:[{site_id:'site-a'}],pilotSiteId:'site-a',pilotRunway:{site_id:'site-a'},pilotReadings:[{id:'r1'}],pilotAudit:{items:[]}};
    const context={
      $:id=>id==='pilot-logout'?{addEventListener:(type,fn)=>{assert.equal(type,'click');handler=fn;}}:null,
      action:(button,job)=>job(),
      pilotRequest:async(path,options)=>{calls.requests.push({path,options});if(reject) throw new Error('offline');},
      S,
      renderPilotHero:()=>calls.renders.push('hero'),
      renderPilotWorkspace:()=>calls.renders.push('workspace'),
      pilotShowLogin:(...args)=>calls.login.push(args),
    };
    vm.runInNewContext(logoutListener,context);
    assert.equal(typeof handler,'function');
    await handler({currentTarget:{}});
    return {S,calls};
  }

  const ok=await runLogout();
  assert.deepEqual(JSON.parse(JSON.stringify(ok.calls.requests)),[{path:'/api/pilot/logout',options:{method:'POST',body:{}}}]);
  assert.equal(ok.S.pilotPrincipal,null);
  assert.deepEqual(JSON.parse(JSON.stringify(ok.S.pilotSites)),[]);
  assert.equal(ok.S.pilotSiteId,null);
  assert.equal(ok.S.pilotRunway,null);
  assert.deepEqual(JSON.parse(JSON.stringify(ok.S.pilotReadings)),[]);
  assert.equal(ok.S.pilotAudit,null);
  assert.deepEqual(ok.calls.renders,['hero','workspace']);
  assert.deepEqual(ok.calls.login,[['Signed out.']]);

  const offline=await runLogout({reject:true});
  assert.equal(offline.S.pilotPrincipal,null);
  assert.deepEqual(offline.calls.renders,['hero','workspace']);
  assert.deepEqual(offline.calls.login,[['Signed out.']]);
});

test('pilotSection scrolls or focuses the matching workspace section and resets to the top for runway',()=>{
  const sectionSource=between(miningSource,'function pilotSection(','\n  function hidePilotErrors(');
  function harness(pilot=PILOT_ON){
    const scrolled=[],focused=[],windows=[];
    const {$,elements}=makeDom();
    const pilotSection=vm.runInNewContext(sectionSource+'\npilotSection',{
      PILOT:pilot,$,window:{scrollTo:options=>windows.push(options)},
    });
    return {pilotSection,elements,scrolled,focused,windows};
  }
  const env=harness(true);
  env.pilotSection('readings');
  assert.deepEqual(JSON.parse(JSON.stringify(env.elements.get('pilot-readings-section').scrolled)),{behavior:'smooth',block:'start'});
  assert.equal(env.elements.get('pilot-readings-section').focused,true);
  env.pilotSection('audit');
  assert.deepEqual(JSON.parse(JSON.stringify(env.elements.get('pilot-audit-section').scrolled)),{behavior:'smooth',block:'start'});
  assert.equal(env.elements.get('pilot-audit-section').focused,true);
  env.pilotSection('continuity');
  assert.deepEqual(JSON.parse(JSON.stringify(env.windows)),[{top:0,behavior:'smooth'}]);

  const off=harness(false);
  off.pilotSection('readings');
  assert.equal(off.elements.get('pilot-readings-section')?.scrolled,undefined);
  assert.deepEqual(off.windows,[]);
});

test('legacy workspace login skips monitor refresh in pilot mode but retains it in the normal workspace',async()=>{
  const loginBlock=between(miningSource,"$('login-form').addEventListener('submit'","$('download-assessment')");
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

// ---------------------------------------------------------------------------
// 5. HTML markup, honest copy and CSS rules.
// ---------------------------------------------------------------------------
test('pilot HTML hides login, hero and workspace by default and exposes the required pilot forms and ids',()=>{
  const login=between(miningHtml,'<section id="pilot-login-panel"','</section>');
  assert.match(login.match(/^<section[^>]*>/)[0],/\bhidden\b/);
  for(const id of ['pilot-login-panel','pilot-login-title','pilot-login-form','pilot-email','pilot-password','pilot-login-status']){
    assert.match(login,new RegExp(`id="${id}"`),`missing login #${id}`);
  }
  assert.match(login,/id="pilot-email"[^>]*type="email"/);
  assert.match(login,/id="pilot-password"[^>]*type="password"/);

  const hero=between(miningHtml,'<section id="pilot-hero"','</section>');
  const heroOpen=hero.match(/^<section[^>]*>/)[0];
  assert.match(heroOpen,/\bhidden\b/);
  assert.match(heroOpen,/aria-labelledby="pilot-hero-title"/);
  for(const id of ['pilot-hours','pilot-when','pilot-assumptions','pilot-asof','pilot-stale-badge','pilot-data-badge','pilot-tank-bar','pilot-tank-fill','pilot-tank-reserve','pilot-delivery','pilot-deadline','pilot-site-label','pilot-imported-note','pilot-tank-figures','pilot-reserve-legend','pilot-capacity-legend']){
    assert.match(hero,new RegExp(`id="${id}"`),`missing hero #${id}`);
  }
  const staleTag=hero.match(/<[^>]*id="pilot-stale-badge"[^>]*>/)[0];
  assert.match(staleTag,/\bhidden\b/,'stale badge should start hidden');
  assert.equal(hero.includes('data-pilot-scenario'),false,'hero must not offer demo scenario buttons');
  assert.equal(hero.includes('pilot-scenario-result'),false);
  for(const label of ['Tanker +12 h','Tanker +24 h','Tanker +48 h','Burn +20%','Reset to demo baseline']){
    assert.equal(miningHtml.includes(label),false,`scenario control ${label} should be removed from pilot HTML`);
  }
  assert.match(hero,/Not a prediction/i);
  assert.match(hero,/not independently verified/i);
  assert.match(hero,/Nothing is ordered, paid or dispatched/);
  assert.match(hero,/href="\/\?pilot=0#continuity\?scope=mine"[^>]*>Exit pilot view</);

  const workspace=miningHtml.slice(miningHtml.indexOf('<section id="pilot-workspace"'),miningHtml.indexOf('<div class="page-heading">'));
  const workspaceOpen=workspace.match(/^<section[^>]*>/)[0];
  assert.match(workspaceOpen,/\bhidden\b/);
  assert.match(workspaceOpen,/aria-labelledby="pilot-workspace-title"/);
  for(const id of [
    'pilot-session-label','pilot-export','pilot-export-all','pilot-refresh','pilot-logout',
    'pilot-manual-form','pilot-site-id','pilot-measured-at','pilot-tank-capacity','pilot-fuel-level',
    'pilot-burn-lph','pilot-reserve-l','pilot-delivery-at','pilot-delivery-l','pilot-delivery-confirmed',
    'pilot-csv-form','pilot-csv-file','pilot-entry-status','pilot-row-errors','pilot-site-list',
    'pilot-readings-section','pilot-readings','pilot-audit-section','pilot-audit',
  ]){
    assert.match(workspace,new RegExp(`id="${id}"`),`missing workspace #${id}`);
  }
  const exportTag=workspace.match(/<[^>]*id="pilot-export"[^>]*>/)[0];
  assert.match(exportTag,/\bhidden\b/);
  assert.match(exportTag,/\bdownload\b/);
  const exportAllTag=workspace.match(/<[^>]*id="pilot-export-all"[^>]*>/)[0];
  assert.match(exportAllTag,/\bhidden\b/);
  assert.match(exportAllTag,/\bdownload\b/);
  assert.match(workspace,/id="pilot-row-errors"[^>]*\bhidden\b/);
  assert.match(workspace,/id="pilot-csv-file"[^>]*type="file"/);
  assert.match(workspace,/not independently verified/i);
  assert.match(workspace,/not a prediction or operational instruction/i);
  assert.match(workspace,/No action is ordered or dispatched/);
});

test('honest pilot copy is present and synthetic scenario fallbacks are absent from pilot surfaces',()=>{
  assert.match(miningSource,/Prototype · pilot-entered reading \(unverified\)/);
  assert.match(miningSource,/user-entered reading, not independently verified/);
  assert.match(miningSource,/Reserve threshold reached about/);
  assert.match(miningSource,/not operational advice/);
  assert.match(miningSource,/Add a manual reading or upload a CSV/);
  assert.match(miningSource,/No synthetic demo values are substituted/);
  assert.match(miningSource,/No pilot readings yet/);
  assert.match(miningSource,/else if \(hoursVal === null\) \{ hoursNode\.textContent\s*=\s*'Not reached in horizon';/,'null runway means not reached in horizon');
  assert.match(miningSource,/else \{ hoursNode\.textContent\s*=\s*'Unavailable';/,'invalid/missing runway must be distinguished as unavailable');
  assert.match(miningSource,/const when = addHoursStamp\(run\.measured_at, hoursVal\);/,'reserve time must be derived from the reading timestamp');
  assert.match(miningSource,/Number\.isFinite\(hoursVal\)/);
  assert.equal(miningSource.includes('Act before'),false,'reserve time must not be phrased as an instruction to act');
  assert.equal(miningHtml.includes('Act before'),false);
  assert.equal(miningHtml.includes('Decision point'),false);
  assert.equal(pilotRequestSource.includes('/api/mining'),false);
  assert.equal(pilotRequestSource.includes('Tanker +'),false);
});

test('pilot CSS hides every legacy view in pilot mode while keeping pilot panels styled',()=>{
  const rules=[...miningCss.matchAll(/([^{}]+)\{([^{}]*)\}/g)];
  const hiddenByPilot=rules.filter(match=>/display\s*:\s*none\s*!important/.test(match[2])&&/html\.pilot-mode/.test(match[1])).map(match=>match[1]).join(',');
  for(const id of ['view-command','view-agents','view-workflows','view-investigations','view-intelligence','view-operations']){
    assert.match(hiddenByPilot,new RegExp(`html\\.pilot-mode\\s+#${id}\\b`),`pilot CSS should hide #${id}`);
  }
  assert.match(miningCss,/html\.pilot-mode\s+main\s*>\s*\.view\s*\{[^}]*display\s*:\s*none\s*!important\}/,'pilot CSS should hide all main>.view entries');
  assert.match(miningCss,/\[hidden\]\s*\{\s*display\s*:\s*none\s*!important/,'[hidden] must override pilot panel display rules by default');
  assert.match(miningCss,/\.pilot-hero(?:[^{}]*)\{\s*display:grid/);
  assert.match(miningCss,/\.pilot-workspace/,'pilot workspace styles should exist');
  assert.match(miningCss,/\.pilot-login/,'pilot login styles should exist');
  assert.match(miningCss,/\.pilot-row-errors/);
  assert.equal(/\.pilot-mode\s+\.pilot-hero[^{]*\{[^}]*display\s*:\s*none/.test(miningCss),false,'pilot mode must not hide its own hero');
});
