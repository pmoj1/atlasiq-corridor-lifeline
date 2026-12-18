'use strict';
(() => {
  const app=window.AtlasIQ;if(!app)return;
  const pilotView=(()=>{try{if(window.AtlasIQPilotMode===true||document.documentElement?.classList?.contains('pilot-mode'))return true;const q=new URLSearchParams(location.search),h=new URLSearchParams(location.hash.split('?')[1]||'');if(q.get('pilot')==='0'||h.get('pilot')==='0')return false;if(q.get('pilot')==='1'||h.get('pilot')==='1')return true;const m=document.querySelector('meta[name="atlasiq-pilot-mode"]');return !!(m&&/^(on|1|true)$/i.test((m.content||'').trim()))||sessionStorage.getItem('atlasiq.pilotMode')==='1';}catch{return false;}})();if(pilotView)return;
  const $=id=>document.getElementById(id);
  const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=String(text??'Unknown');if(cls)n.className=cls;return n;};
  const time=value=>{if(!value)return 'Not supplied';const date=new Date(value);return Number.isNaN(date.getTime())?'Invalid timestamp':date.toLocaleString('en-AU',{timeZone:'Australia/Perth',dateStyle:'medium',timeStyle:'short'})+' AWST';};
  const label=value=>String(value||'Unknown').replaceAll('_',' ');
  const state=()=>app.state();
  let brief=null,provenance=null,incident=null,selectedNode=null,graphSignature='',timer,activeDialog,lastGraphAsset,incidentLoading=false;
  const cachedProvenance=new Map();
  const request=app.api;
  function link(title,url){if(typeof url!=='string'||!url.trim())return node('span','Source URL unavailable');const a=node('a',title);try{const u=new URL(url,location.origin);if(!['https:','http:'].includes(u.protocol)||u.username||u.password)return node('span','Source URL unavailable');a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';}catch{return node('span','Source URL unavailable');}return a;}
  function button(title,action,cls='quiet'){const b=node('button',title,cls);b.type='button';b.addEventListener('click',action);return b;}
  function field(root,title,value){const row=node('dl',undefined,'detail-row');row.append(node('dt',title),node('dd',value));root.append(row);}
  function showDialog(title,content){
    activeDialog?.close();activeDialog?.remove();
    const dialog=node('dialog',undefined,'source-dialog');activeDialog=dialog;
    const header=node('div',undefined,'panel-heading'),heading=node('h2',title);heading.id='source-dialog-title';
    dialog.setAttribute('aria-labelledby',heading.id);header.append(heading,button('Close',()=>dialog.close()));dialog.append(header,content);
    document.body.append(dialog);dialog.addEventListener('close',()=>{dialog.remove();if(activeDialog===dialog)activeDialog=null;},{once:true});dialog.showModal();
  }
  async function getProvenance(run){
    if(!cachedProvenance.has(run.id))cachedProvenance.set(run.id,await request(run.provenance_url));
    return cachedProvenance.get(run.id);
  }
  async function inspectSource(run,sourceId){
    const content=node('div');content.append(node('p','Loading recorded evidence…'));showDialog('Source provenance',content);
    try{
      const data=await getProvenance(run);content.replaceChildren();
      content.append(node('p',data.notice,'info-bar'));
      field(content,'Analysis run',run.id);field(content,'Recorded snapshot',time(data.recorded_snapshot.as_of));
      const sources=sourceId?data.sources.filter(source=>source.id===sourceId):data.sources;
      if(!sources.length)content.append(node('p','This source ID is not present in the recorded snapshot.','gap'));
      for(const source of sources){
        const section=node('section',undefined,'provenance-source');section.append(node('h3',source.title||source.id));
        field(section,'Evidence ID',source.id);field(section,'Record type',source.kind==='forecast'?'Model forecast / illustrative location':'External event report / impact unverified');
        field(section,'Health when recorded',label(source.health));field(section,'Observed at',time(source.observed_at));field(section,'Retrieved at',time(source.retrieved_at));
        if(source.kind==='forecast'){
          field(section,'Forecast valid window',`${time(source.forecast_valid_at)} to ${time(source.forecast_valid_until)}`);
          field(section,'Model initialization',time(source.model_run_at));field(section,'Temporal basis',source.temporal_resolution||'Unknown');
          const point=data.recorded_snapshot.weather_context?.weather?.sites?.find(p=>'weather:'+p.name===source.id);
          const table=node('table'),head=node('tr');['Valid time','Rain / mm','Wind / km/h','Temperature / °C'].forEach(x=>head.append(node('th',x)));const thead=node('thead');thead.append(head);table.append(thead);const body=node('tbody');
          for(const hour of point?.hours||[]){const row=node('tr');[time(hour.time),hour.rain_mm??'Unavailable',hour.wind_kmh??'Unavailable',hour.temp_c??'Unavailable'].forEach(x=>row.append(node('td',x)));body.append(row);}
          table.append(body);const details=node('details'),scroll=node('div',undefined,'table-scroll');scroll.append(table);details.append(node('summary',`${point?.hours?.length||0} recorded hourly values`),scroll);section.append(details);
        }
        section.append(link('Original source',source.url));if(source.request_url)section.append(node('span',' · '),link('Exact forecast request',source.request_url));
        (source.gaps||[]).forEach(gap=>section.append(node('p',gap,'gap')));content.append(section);
      }
      const receipts=node('details');receipts.append(node('summary','Actual model request receipts'),node('pre',JSON.stringify(run.model_calls||[],null,2)));content.append(receipts);
      content.append(node('p','The record above is historical. Current cached feed health is shown separately in the workspace. No operational action was executed.','boundary-note'));
    }catch(error){content.replaceChildren(node('p',`Evidence unavailable: ${error.message}. The saved analysis has not been revalidated.`,'gap'));}
  }
  function renderBriefing(){
    if(!brief)return;
    state().externalBrief=brief;
    const run=brief.latest_successful_run;
    for(const id of ['command-live-brief','intelligence-live-brief']){
      const root=$(id);if(!root)continue;root.replaceChildren();
      const current=brief.current_freshness?.weather||{};
      const meta=node('div',undefined,'brief-meta');meta.append(node('span',`Current forecast: ${label(current.status)}`,'state '+current.status),node('span',`Feed retrieved ${time(current.fetched_at)}`));root.append(meta);
      if(!run){root.append(node('p','No successful live-model analysis is recorded. Source monitoring and deterministic calculations remain available.','empty'),button('Open agent configuration',()=>app.navigate('agents')));continue;}
      root.append(node('p',`Recorded analysis ${time(run.finished_at)} · ${run.model_calls?.length||0} provider responses`,'subtle'),node('p',run.narrative||run.artifact?.summary||'No narrative supplied.'));
      root.append(button('Inspect recorded sources',()=>inspectSource(run)));
      if(brief.latest_attempt?.id!==run.id)root.append(node('p',`Most recent attempt: ${label(brief.latest_attempt?.status)}. This report retains the earlier successful result.`,'gap'));
      if(id==='intelligence-live-brief'){
        for(const agent of run.agents||[]){const details=node('details');details.append(node('summary',agent.agent),node('p',agent.summary));for(const finding of agent.findings||[]){const row=node('article',undefined,'finding');row.append(node('p',finding.finding),button(finding.source_id,()=>inspectSource(run,finding.source_id),'text-action'));details.append(row);}(agent.gaps||[]).forEach(gap=>details.append(node('p',gap,'gap')));root.append(details);}
      }
      root.append(node('p','AI interpretation of real forecasts at illustrative coordinates. Mine impacts and the separate fuel scenario remain unverified.','boundary-note'));
    }
    $('shell-health').textContent=`Forecast ${label(brief.current_freshness?.weather?.status)} · AI ${brief.connection.verified?'verified this session':brief.connection.configured?(run?'configured; recorded run available':'configured; no successful run'):'unavailable'} · Demo workspace`;
    renderGlobalMetrics();renderExecutiveContext();
  }
  function renderExecutiveContext(){
    let root=$('executive-live-context');if(!root){root=node('section',undefined,'panel');root.id='executive-live-context';$('view-executive').append(root);}
    root.replaceChildren(node('h2','External intelligence context'));
    const run=brief?.latest_successful_run;
    root.append(node('p','Separate from the synthetic financial assessment. No current mine impact is established.','boundary-note'));
    if(run){root.append(node('p',`Recorded ${time(run.finished_at)} / ${run.id}`),node('p',run.narrative),button('Inspect source evidence',()=>inspectSource(run)));}
    else root.append(node('p','No completed live intelligence analysis is available.','empty'));
  }
  function renderGlobalMetrics(){
    let root=$('global-record-metrics');if(!root){root=node('section',undefined,'global-records');root.id='global-record-metrics';root.setAttribute('aria-label','Global record coverage');const disclosure=node('details',undefined,'coverage-disclosure');disclosure.append(node('summary','Coverage and cached records'),root);document.querySelector('.metric-strip').before(disclosure);}
    const s=state(),network=s.network,weather=brief?.current_freshness?.weather,geoWeather=s.geospatial?.layers?.find(layer=>layer.id==='weather'),geoEvents=s.geospatial?.layers?.find(layer=>layer.id==='events');root.replaceChildren();
    for(const [title,value,basis,view] of [['Configured assets',network?.assets?.length??'—','Synthetic / no telemetry','operations'],['Incoming shipments',network?.shipments?.length??'—','Synthetic / commitments unverified','operations'],['Resource models',network?.resources?.length??'—','Scenario assumptions','continuity'],['Map forecast points',geoWeather?.total_count??weather?.site_count??'—',geoWeather?`Australia + demo reference points / ${label(geoWeather.status)}`:`Cached forecast / ${label(weather?.status)}`,'map-sources'],['Map catalogue reports',geoEvents?.total_count??s.evidence.length,'Worldwide earthquake context / impact unverified','map-sources'],['Recorded live analysis',brief?.latest_successful_run?'Completed':'None',brief?.latest_successful_run?time(brief.latest_successful_run.finished_at):'No model result available','agents']]){const metric=button('',()=>{if(view==='map-sources'){app.navigate('command');const manager=document.querySelector('.map-manager');if(manager)manager.open=true;}else app.navigate(view);},'coverage-metric');metric.append(node('span',title),node('strong',value),node('small',basis));root.append(metric);}
  }
  async function loadBrief(){
    clearTimeout(timer);
    try{
      brief=await request('/api/v1/intelligence/briefing');renderBriefing();
      if(brief.latest_successful_run){
        provenance=await getProvenance(brief.latest_successful_run);renderExecution();
      }
    }catch(error){$('shell-health').textContent='Connection unavailable / retaining last known records';for(const id of ['command-live-brief','intelligence-live-brief']){$(id)?.querySelector('.connection-error')?.remove();$(id)?.append(node('p',`Refresh failed: ${error.message}. Displayed records retain their original timestamps.`,'connection-error gap'));}}
    finally{timer=setTimeout(loadBrief,30000);}
  }
  function renderExecution(){
    let root=$('command-execution');if(!root){root=node('details',undefined,'panel execution-drawer');root.id='command-execution';$('view-command').append(root);}
    root.replaceChildren(node('summary','Recorded agent activity'));
    const events=provenance?.events||[];
    if(!events.length){root.append(node('p','No execution events recorded.','empty'));return;}
    const row=node('div',undefined,'execution-stages');events.forEach(event=>{const item=node('article',undefined,'execution-stage');item.append(node('strong',event.actor||'Coordinator'),node('span',`${label(event.tool||event.stage)} / ${label(event.status)}`),node('time',time(event.at)));row.append(item);});root.append(row);
  }
  function relatedIds(graph,id,direction){
    const reached=new Set(id?[id]:[]),queue=id?[id]:[];
    while(queue.length){const key=queue.shift();for(const edge of graph.edges){const next=direction==='upstream'&&edge.to_id===key?edge.from_id:direction==='downstream'&&edge.from_id===key?edge.to_id:null;if(next&&!reached.has(next)){reached.add(next);queue.push(next);}}}return reached;
  }
  function renderGraph(){
    const graph=state().network?.graph,root=$('dependency-graph');if(!root||!graph)return;
    if(!$('graph-filter')){
      const controls=node('div',undefined,'monitor-controls'),searchLabel=node('label','Find entity'),search=node('input');search.id='graph-filter';search.type='search';search.placeholder='Site, resource, shipment…';searchLabel.append(search);
      const directionLabel=node('label','Trace'),direction=node('select');direction.id='graph-direction';[['both','All related'],['upstream','Upstream'],['downstream','Downstream']].forEach(([value,title])=>{const option=node('option',title);option.value=value;direction.append(option);});directionLabel.append(direction);controls.append(searchLabel,directionLabel,button('Reset selection',()=>{selectedNode=null;state().selectedEntity=null;search.value='';drawGraph(graph);}));root.closest('.dependency-layout').before(controls);search.addEventListener('input',()=>drawGraph(graph));direction.addEventListener('change',()=>drawGraph(graph));
    }
    const asset=state().network.assets.find(a=>a.key===state().selectedAsset);
    const signature=JSON.stringify([graph,asset?.id,state().selectedEntity]);if(signature===graphSignature)return;graphSignature=signature;
    const requested=graph.nodes.find(n=>n.id===state().selectedEntity);if(requested)selectedNode=requested.id;else if(asset&&asset.id!==lastGraphAsset)selectedNode=asset.id;lastGraphAsset=asset?.id;drawGraph(graph);
  }
  function drawGraph(graph){
    const root=$('dependency-graph'),query=$('graph-filter').value.trim().toLowerCase(),direction=$('graph-direction').value;
    const reached=direction==='both'?new Set([...relatedIds(graph,selectedNode,'upstream'),...relatedIds(graph,selectedNode,'downstream')]):relatedIds(graph,selectedNode,direction);
    const columns={incidents:0,assets:1,suppliers:2,routes:2,shipments:3,resources:4,sites:5};const groups=new Map();
    for(const item of graph.nodes){const col=columns[item.kind]??1;if(!groups.has(col))groups.set(col,[]);groups.get(col).push(item);}
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');const maxRows=Math.max(1,...[...groups.values()].map(a=>a.length));const height=Math.max(300,maxRows*92+30);svg.setAttribute('viewBox',`0 0 1110 ${height}`);svg.setAttribute('role','group');svg.setAttribute('aria-label','Stored operational dependency graph');
    const create=(tag,attrs,text)=>{const n=document.createElementNS(svg.namespaceURI,tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,String(v)));if(text!==undefined)n.textContent=text;return n;};const positions=new Map();
    groups.forEach((items,col)=>items.forEach((item,index)=>positions.set(item.id,{x:20+col*180,y:24+index*92})));
    for(const edge of graph.edges){const a=positions.get(edge.from_id),b=positions.get(edge.to_id);if(!a||!b)continue;const active=reached.has(edge.from_id)&&reached.has(edge.to_id);const line=create('path',{d:`M${a.x+150},${a.y+30} C${a.x+178},${a.y+30} ${b.x-28},${b.y+30} ${b.x},${b.y+30}`,fill:'none',stroke:active?'#5c8dff':'#394a5e','stroke-width':active?2:1,'stroke-dasharray':edge.relationship.includes('Unconfirmed')?'4 3':'none'});line.append(create('title',{},`${edge.relationship} / source field ${edge.field}`));svg.append(line);}
    for(const item of graph.nodes){const p=positions.get(item.id),match=!query||`${item.name} ${item.key} ${item.kind}`.toLowerCase().includes(query),highlight=selectedNode===item.id;const group=create('g',{role:'button',tabindex:0,'aria-label':`${item.name}, ${item.kind}, synthetic`,'aria-pressed':highlight,opacity:match?1:0.28});group.append(create('rect',{x:p.x,y:p.y,width:150,height:66,rx:4,fill:highlight?'#203356':'#151e29',stroke:highlight?'#5c8dff':'#394a5e','stroke-width':highlight?2:1}));
      const words=(item.name||item.key).split(' ');let lines=[''];words.forEach(word=>{let last=lines.length-1;if((lines[last]+' '+word).length>22&&lines[last])lines.push(word);else lines[last]+=(lines[last]?' ':'')+word;});lines.slice(0,2).forEach((text,index)=>group.append(create('text',{x:p.x+10,y:p.y+20+index*15,fill:'#e5edf5','font-size':11},text)));group.append(create('text',{x:p.x+10,y:p.y+55,fill:'#93a4b8','font-size':9},`${item.kind} / simulated`));
      const select=()=>{selectedNode=item.id;const asset=state().network.assets.find(a=>a.id===item.id);if(asset)app.selectAsset(asset.key);drawGraph(graph);};group.addEventListener('click',select);group.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();select();}});svg.append(group);
    }
    if(selectedNode){state().selectedEntity=selectedNode;if(state().view==='operations'&&location.hash.startsWith('#operations')){const [view,query]=location.hash.slice(1).split('?'),params=new URLSearchParams(query);params.set('entity',selectedNode);history.replaceState(null,'',`#${view}?${params}`);}}
    root.replaceChildren(svg);const inspector=$('dependency-inspector');inspector.replaceChildren();const selected=graph.nodes.find(n=>n.id===selectedNode);
    if(selected){inspector.append(node('h3',selected.name));field(inspector,'Record ID',selected.id);field(inspector,'Type',selected.kind);field(inspector,'Source',selected.source);field(inspector,'Verification','Synthetic / unverified');if(selected.kind==='shipments'){field(inspector,'Quantity',`${selected.quantity_l??'Unknown'} L`);field(inspector,'ETA',`${selected.eta_hours??'Unknown'} scenario hours`);field(inspector,'Confirmed',selected.confirmed?'Yes':'No');}
      inspector.append(node('h3','Stored relationships'));for(const edge of graph.edges.filter(e=>e.from_id===selected.id||e.to_id===selected.id)){const other=graph.nodes.find(n=>n.id===(edge.from_id===selected.id?edge.to_id:edge.from_id));inspector.append(button(`${edge.relationship}: ${other?.name||'Missing entity'}`,()=>{selectedNode=other?.id;drawGraph(graph);},'text-action'));}
    }else inspector.append(node('p','Select a record to trace stored upstream and downstream relationships.','empty'));
    inspector.append(node('p',graph.basis,'boundary-note'));(graph.gaps||[]).forEach(g=>inspector.append(node('p',g.reason,'gap')));
    let table=$('shipment-records');if(!table){table=node('section',undefined,'panel');table.id='shipment-records';$('view-operations').append(table);}table.replaceChildren(node('h2','Incoming shipment register'));
    for(const shipment of state().network.shipments){const item=node('article',undefined,'evidence-record');item.append(node('strong',shipment.name),node('p',`${shipment.quantity_l} L / ETA ${shipment.eta_hours} h / ${shipment.confirmed?'confirmed':'unconfirmed scenario'}`),button('Trace shipment',()=>{selectedNode=shipment.id;drawGraph(graph);root.scrollIntoView({block:'center'});}));table.append(item);}
  }
  async function loadIncident(){
    const id=state().network?.incidents?.[0]?.id;if(!id||!$('incident-state-detail')||incidentLoading)return;incidentLoading=true;
    try{const [detail,audit]=await Promise.all([request(`/api/v1/incidents/${id}`),request(`/api/v1/incidents/${id}/audit`)]);incident=detail.incident;const root=$('incident-state-detail');root.replaceChildren(node('h3',incident.name));field(root,'State',label(incident.state));field(root,'Version',incident.version);field(root,'Verification',label(incident.verification));field(root,'Record ID',incident.id);root.append(node('p','Lifecycle status records internal demonstration review. It does not verify a real weather event or execute an action.','boundary-note'));
      const select=$('incident-next-state');select.replaceChildren(...detail.allowed_transitions.map(value=>{const option=node('option',label(value));option.value=value;return option;}));const history=$('incident-audit');history.replaceChildren();if(!audit.items.length)history.append(node('p','No lifecycle transition recorded.','empty'));audit.items.forEach(event=>{const row=node('article',undefined,'event');row.append(node('strong',`${label(event.from_state)} → ${label(event.state)}`),node('p',`${event.actor} / ${event.reason}`),node('time',time(event.at)));history.append(row);});
    }catch(error){$('incident-state-detail').replaceChildren(node('p',`Incident unavailable: ${error.message}`,'gap'));}finally{incidentLoading=false;}
  }
  $('incident-transition-form')?.addEventListener('submit',async event=>{event.preventDefault();if(!incident)return;const submit=event.submitter;submit.disabled=true;try{await request(`/api/v1/incidents/${incident.id}/transitions`,{state:$('incident-next-state').value,expected_version:incident.version,actor:$('incident-actor').value.trim(),reason:$('incident-reason').value.trim()});$('incident-reason').value='';await app.refreshNetwork();await loadIncident();}catch(error){$('incident-state-detail').append(node('p',`Not saved: ${error.message}. Reloading the current incident version.`,'gap'));await loadIncident();}finally{submit.disabled=false;}});
  function saveLayout(){try{localStorage.setItem('atlasiq.demo.layout.v1',JSON.stringify({preset:$('layout-preset').value,height:document.querySelector('.map-panel').style.height,feed:document.documentElement.style.getPropertyValue('--feed-width'),inspector:document.documentElement.style.getPropertyValue('--inspector-width')}));}catch{}}
  function preset(value,navigate=true){document.body.dataset.layout=value;if(navigate){app.setScope(value==='mining'||value==='executive'?'mine':'global');app.navigate(value==='weather'?'intelligence':value==='executive'?'executive':'command');}saveLayout();}
  $('layout-preset').addEventListener('change',event=>preset(event.target.value));
  $('layout-reset').addEventListener('click',()=>{document.querySelector('.map-panel').style.height='';document.documentElement.style.removeProperty('--feed-width');document.documentElement.style.removeProperty('--inspector-width');for(const {input,value} of widthControls.values())input.value=String(value);$('layout-preset').value='global';preset('global');});
  const widthControls=new Map();
  const sizes=node('details',undefined,'panel-sizes');sizes.append(node('summary','Panel widths'));for(const [key,title,min,max,value] of [['feed','Feed',180,320,228],['inspector','Inspector',240,360,272]]){const wrap=node('label',title),input=node('input');input.type='range';input.min=min;input.max=max;input.value=value;input.dataset.layoutWidth=key;widthControls.set(key,{input,min,max,value});input.setAttribute('aria-label',title+' width');input.addEventListener('input',()=>{document.documentElement.style.setProperty(`--${key}-width`,input.value+'px');saveLayout();});wrap.append(input);sizes.append(wrap);}$('layout-reset').after(sizes);
  try{const pref=JSON.parse(localStorage.getItem('atlasiq.demo.layout.v1')||'null');if(pref&&['global','mining','weather','executive'].includes(pref.preset)){$('layout-preset').value=pref.preset;document.body.dataset.layout=pref.preset;for(const key of ['feed','inspector'])if(/^\d{3}px$/.test(pref[key])&&parseInt(pref[key])<=360&&parseInt(pref[key])>=180)document.documentElement.style.setProperty(`--${key}-width`,pref[key]);if(/^\d{3,4}(?:\.\d{1,3})?px$/.test(pref.height)&&parseFloat(pref.height)>=360&&parseFloat(pref.height)<=1000)document.querySelector('.map-panel').style.height=pref.height;}}catch{}
  // Mirror restored CSS values in the range controls; a CSS preference and its
  // editor must represent the same width after reload. Do not reset geometry.
  for(const [key,{input,min,max,value}] of widthControls){
    const stored=document.documentElement.style.getPropertyValue(`--${key}-width`).trim();
    const restored=/^\d{3}px$/.test(stored)?parseInt(stored,10):value;
    input.value=String(Math.min(max,Math.max(min,restored)));
    if(stored)document.documentElement.style.setProperty(`--${key}-width`,input.value+'px');
  }
  // A saved perspective is a default only. Explicit deep-link view/scope/entity
  // context belongs to the URL and must not be overwritten by local storage.
  if(!location.hash.replace(/^#/,''))preset($('layout-preset').value,true);
  new ResizeObserver(saveLayout).observe(document.querySelector('.map-panel'));
  function clock(){const now=new Date();$('shell-clock').textContent=now.toLocaleTimeString('en-GB',{timeZone:'Australia/Perth',hour:'2-digit',minute:'2-digit'})+' AWST / '+now.toLocaleTimeString('en-GB',{timeZone:'UTC',hour:'2-digit',minute:'2-digit'})+' UTC';}clock();setInterval(clock,30000);
  document.querySelectorAll('[data-view]').forEach((item,index)=>{item.title=`${item.textContent.trim()} (Alt+${index+1})`;});
  document.addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'){event.preventDefault();$('global-search').focus();}if(event.altKey&&!event.ctrlKey&&!event.metaKey&&!event.target.closest('input,textarea,select')){const nav=[...document.querySelectorAll('[data-view]')][Number(event.key)-1];if(nav){event.preventDefault();nav.click();}}});
  window.addEventListener('atlasiq:state',()=>{renderGlobalMetrics();renderGraph();const id=state().network?.incidents?.[0]?.id;if(id&&incident?.id!==id)loadIncident();});
  window.addEventListener('atlasiq:source',event=>{app.navigate('intelligence');if(event.detail?.eventId){const source=state().evidence.find(e=>e.id===event.detail.eventId);if(source){const content=node('div');content.append(node('h3',source.title),node('p',source.summary),link('Original report',source.url));field(content,'Observed',time(source.observed_at));field(content,'Retrieved',time(source.retrieved_at));field(content,'Health',label(source.health));showDialog('External event / impact unverified',content);}}});
  async function loadLegacyStatus(){
    try{
      const value=await request('/api/v1/legacy/status');
      document.querySelectorAll('[data-legacy-desk]').forEach(link=>{
        const enabled=value.status==='available'&&value.url==='http://127.0.0.1:8770';
        link.setAttribute('aria-disabled',String(!enabled));link.title=value.notice;
        if(enabled)link.href=value.url;else link.removeAttribute('href');
        let text=link.querySelector('[data-legacy-label]');if(!text){text=node('span');text.dataset.legacyLabel='';for(const child of [...link.childNodes])if(child.nodeType===3)child.remove();link.append(text);}
        text.textContent=enabled?'Separate legacy Australia desk ↗':'Legacy Australia desk unavailable';
      });
    }catch{document.querySelectorAll('[data-legacy-desk]').forEach(link=>{link.removeAttribute('href');link.setAttribute('aria-disabled','true');link.title='Availability check failed. Original local desk remains separate; no working destination confirmed.';});}
  }
  loadLegacyStatus();window.addEventListener('focus',loadLegacyStatus);
  renderGraph();loadIncident();loadBrief();
})();
