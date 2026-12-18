import * as maplibre from './vendor/maplibre-gl.mjs';
const __pilotView=(()=>{try{if(window.AtlasIQPilotMode===true||document.documentElement?.classList?.contains('pilot-mode'))return true;const q=new URLSearchParams(location.search),h=new URLSearchParams(location.hash.split('?')[1]||'');if(q.get('pilot')==='0'||h.get('pilot')==='0')return false;if(q.get('pilot')==='1'||h.get('pilot')==='1')return true;const m=document.querySelector('meta[name="atlasiq-pilot-mode"]');return !!(m&&/^(on|1|true)$/i.test((m.content||'').trim()))||sessionStorage.getItem('atlasiq.pilotMode')==='1';}catch{return false;}})();
if (!__pilotView) {

// One self-hosted GPU renderer; the original SVG remains the no-WebGL fallback.
maplibre.setWorkerUrl('/assets/vendor/maplibre-gl-worker.mjs');
maplibre.setWorkerCount(1);
const container = document.getElementById('maplibre-canvas');
const shell = document.getElementById('map-shell');
let map, loaded = false, fallback = false, lastData = '', lastScope, lastSelected, hadAssets=false;
let labelMarkers=[],lastLabelKey='', requestedBounds=null, activeRegion='';
const empty = () => ({type:'FeatureCollection',features:[]});
const state = () => window.AtlasIQ?.state();
const feature = (geometry, properties) => ({type:'Feature',geometry,properties});
const collection = features => ({type:'FeatureCollection',features});
function showFallback(message) {
  fallback = true;
  shell.classList.remove('vector-ready');
  container.dataset.ready = 'false';
  document.getElementById('geometry-status').textContent = message;
  document.getElementById('map-projection').disabled = true;
  document.getElementById('map-fallback').textContent = loaded ? 'Vector' : 'SVG';
}
// Actual deck.gl rendering is optional; a failed GPU adapter preserves native
// MapLibre layers, and SVG remains available when WebGL itself is unavailable.
let deckModule, deckOverlay, deckStatus='loading', apiCollection=null, basemap='Natural Earth reference', switchingStyle=false;
let deckGeneration=0,styleGeneration=0;
const layerPreferences={};
const hazardLayers=['floods','fires','cyclones'];
const lineLayers=['routes','roads'];
const layerNames=[...hazardLayers,'roads','assets','routes','events','weather','aircraft','news'];
const validPoint=p=>Array.isArray(p)&&p.length>=2&&Number.isFinite(p[0])&&Number.isFinite(p[1])&&Math.abs(p[0])<=180&&Math.abs(p[1])<=90;
function validGeometry(g){
  if(!g||!Array.isArray(g.coordinates))return false;
  const line=c=>Array.isArray(c)&&c.length>=2&&c.length<=20000&&c.every(validPoint);
  const polygon=c=>Array.isArray(c)&&c.length>0&&c.every(r=>line(r)&&r.length>=4&&r[0][0]===r.at(-1)[0]&&r[0][1]===r.at(-1)[1]);
  return g.type==='Point'?validPoint(g.coordinates):g.type==='MultiPoint'?g.coordinates.every(validPoint):g.type==='LineString'?line(g.coordinates):g.type==='MultiLineString'?g.coordinates.every(line):g.type==='Polygon'?polygon(g.coordinates):g.type==='MultiPolygon'?g.coordinates.every(polygon):false;
}
function layerSettings(id){
  const old={assets:'layer-assets',routes:'layer-corridor',events:'layer-context'}[id];
  return {visible:layerPreferences[id]?.visible??(old?document.getElementById(old)?.checked!==false:true),opacity:layerPreferences[id]?.opacity??1};
}
function mapFeatures(s){
  if(apiCollection)return apiCollection.features;
  const items=[];
  for(const asset of s.network?.assets||[])if(validPoint([asset.lon,asset.lat]))items.push(feature({type:'Point',coordinates:[asset.lon,asset.lat]},{...asset,layer:'assets',source:asset.source||'Stored operational record'}));
  for(const route of s.network?.routes||[])if(validGeometry({type:'LineString',coordinates:route.coordinates}))items.push(feature({type:'LineString',coordinates:route.coordinates},{...route,layer:'routes',source:route.source||'Stored route reference'}));
  for(const event of s.evidence||[])if(validPoint([event.lon,event.lat]))items.push(feature({type:'Point',coordinates:[event.lon,event.lat]},{...event,layer:'events',name:event.title,source_url:event.url,status:event.health,source:event.source||'External source context'}));
  const weather=s.monitor?.weather;
  for(const site of weather?.sites||[]){
    const hour=site.hours?.[s.weatherHour||0];
    if(!hour||!validPoint([site.lon,site.lat]))continue;
    items.push(feature({type:'Point',coordinates:[site.lon,site.lat]},{id:'weather:'+site.name,layer:'weather',name:site.name,source:weather.model||'Cached point forecast',source_url:weather.source_url,observed_at:weather.model_run_at??null,retrieved_at:weather.fetched_at,valid_at:hour.time,status:s.monitor.status,rain_mm:hour.rain_mm,wind_kmh:hour.wind_kmh,temp_c:hour.temp_c,simulated:false}));
  }
  return items;
}
function selectFeature(value){
  if(!value)return;
  const p=value.properties||{};
  if(p.layer==='assets'&&p.key){window.AtlasIQ?.setScope('mine',false);window.AtlasIQ?.selectAsset(p.key);}
  if(p.layer==='events'&&p.id)window.dispatchEvent(new CustomEvent('atlasiq:source',{detail:{eventId:p.id}}));
}
function deckFailure(){
  const overlay=deckOverlay;deckOverlay=null;deckStatus='unavailable';container.dataset.deckStatus=deckStatus;if(map?.getCanvas()){map.getCanvas().dataset.deckStatus=deckStatus;map.getCanvas().dataset.deckRendered='false';}
  try{if(overlay)map.removeControl(overlay);}catch{/* Native map remains independent of overlay cleanup. */}
  if(loaded&&!fallback)document.getElementById('geometry-status').textContent='MapLibre reference / deck.gl unavailable; native layers retained';
  update();
}
function updateDeck(features){
  if(!deckOverlay||!deckModule)return;
  try{
    const colors={assets:[54,181,217,230],routes:[228,182,93,230],events:[243,154,70,230],weather:[92,141,255,190],floods:[52,163,224,75],fires:[235,111,58,75],cyclones:[181,113,224,50],roads:[245,151,66,230],aircraft:[226,172,232,240],news:[151,195,151,210]};
    const selected=state()?.network?.assets?.find(a=>a.key===state()?.selectedAsset)?.id;
    const layers=layerNames.map(id=>new deckModule.GeoJsonLayer({
      id:'deck-'+id,data:collection(features.filter(f=>(f.properties?.layer||f.properties?.layer_id)===id)),
      pickable:true,visible:layerSettings(id).visible,opacity:layerSettings(id).opacity,
      stroked:true,filled:true,pointType:'circle',pointRadiusUnits:'pixels',getPointRadius:id==='weather'?9:6,
      lineWidthUnits:'pixels',getLineWidth:id==='routes'?2.5:1.5,lineWidthMinPixels:1,pointRadiusMinPixels:4,
      getFillColor:f=>hazardLayers.includes(id)&&f.properties.status==='stale'?[99,116,136,35]:id==='assets'&&f.properties.id===selected?[228,182,93,255]:['events','aircraft'].includes(id)&&f.properties.status!=='current'?[99,116,136,160]:colors[id],
      getLineColor:hazardLayers.includes(id)?[...colors[id].slice(0,3),200]:lineLayers.includes(id)?colors[id]:[229,237,245,230],lineAntialiasing:true,
      updateTriggers:{getFillColor:[selected]},
      onClick:info=>{if(info.object){const p=info.object.properties||{},canvas=map.getCanvas();canvas.dataset.lastPickedFeature=String(info.object.id||p.id||'').slice(0,128);canvas.dataset.lastPickedLayer=id;window.dispatchEvent(new CustomEvent('atlasiq:map-feature-select',{detail:{feature:info.object}}));}},
    }));
    deckOverlay.setProps({layers});
    const canvas=map.getCanvas();canvas.dataset.deckStatus=deckStatus;canvas.dataset.deckFeatureCounts=JSON.stringify(Object.fromEntries(layerNames.map(id=>[id,features.filter(f=>(f.properties?.layer||f.properties?.layer_id)===id).length])));container.dataset.deckStatus=deckStatus;
  }catch{deckFailure();}
}
async function installDeck(){
  const generation=++deckGeneration;
  try{
    deckModule=await import('./vendor/deck-gl9.4.2.mjs');
    if(generation!==deckGeneration||switchingStyle)return;
    deckOverlay=new deckModule.MapLibreOverlay({interleaved:true,layers:[],onAfterRender:()=>{if(generation===deckGeneration&&map?.getCanvas())map.getCanvas().dataset.deckRendered='true';},onError:()=>{if(generation===deckGeneration)deckFailure();},
      getTooltip:({object})=>{if(!object)return null;const p=object.properties||{};return {text:[p.name||p.title||p.id,p.simulated?'Synthetic operational record':p.layer==='weather'?'Point forecast; not observed conditions':'Source record',p.source||'Source unavailable',p.geometry_role?'Geometry: '+p.geometry_role:null,p.temporal_state?'Validity: '+p.temporal_state:null,p.closure_type?'Road notice: '+p.closure_type:null,p.provider_action?'Provider action: '+p.provider_action:null,p.status?'Status: '+p.status:null,p.observed_at?'Observed/model run: '+p.observed_at:null,p.valid_at?'Forecast valid: '+p.valid_at:null,p.layer==='weather'?'Rain: '+(Number.isFinite(p.rain_mm)?p.rain_mm+' mm':'unknown')+' · Wind: '+(Number.isFinite(p.wind_kmh)?p.wind_kmh+' km/h':'unknown'):null,p.retrieved_at?'Retrieved: '+p.retrieved_at:null,p.source_url||p.url].filter(Boolean).join('\n')};}});
    map.addControl(deckOverlay);deckStatus='ready';update();
  }catch{if(generation===deckGeneration)deckFailure();}
}
function viewport(){
  if(!loaded)return;const b=map.getBounds();
  const wrap=lon=>((lon+180)%360+360)%360-180,full=b.getEast()-b.getWest()>=360;
  window.dispatchEvent(new CustomEvent('atlasiq:map-viewport',{detail:{west:full?-180:wrap(b.getWest()),east:full?180:wrap(b.getEast()),south:Math.max(-90,b.getSouth()),north:Math.min(90,b.getNorth()),zoom:map.getZoom()}}));
}
window.addEventListener('atlasiq:map-data',event=>{
  const data=event.detail?.collection;if(data?.type!=='FeatureCollection'||!Array.isArray(data.features))return;
  apiCollection=collection(data.features.slice(0,2000).filter(f=>f?.type==='Feature'&&validGeometry(f.geometry)));
  lastData='';update();
});
window.addEventListener('atlasiq:map-feature-select',event=>selectFeature(event.detail?.feature));
window.addEventListener('atlasiq:map-controls',event=>{
  const data=event.detail||{};
  for(const [id,value] of Object.entries(data.layers||{}))if(layerNames.includes(id)||id==='rail'){
    layerPreferences[id]={...layerPreferences[id],...(typeof value.visible==='boolean'?{visible:value.visible}:{}),...(Number.isFinite(value.opacity)?{opacity:Math.max(0,Math.min(1,value.opacity))}:{})};
    const old={assets:'layer-assets',routes:'layer-corridor',events:'layer-context'}[id];if(old&&typeof value.visible==='boolean')document.getElementById(old).checked=value.visible;
  }
  if(data.fitBounds)navigateBounds(data.fitBounds,data.region||'');
  if(data.selectedFeatureId){const selected=apiCollection?.features.find(f=>String(f.id||f.properties?.id)===String(data.selectedFeatureId));selectFeature(selected);}
  update();
});
for(const [id,layer] of [['layer-assets','assets'],['layer-corridor','routes'],['layer-context','events']])document.getElementById(id)?.addEventListener('change',()=>{layerPreferences[layer]={...layerPreferences[layer],visible:document.getElementById(id).checked};update();});
window.AtlasIQMap={status:()=>({renderer:'MapLibre 6.21.0',deck:'9.4.2',deckStatus,basemap,projection:map?.getProjection()?.type||null,featureCounts:Object.fromEntries(layerNames.map(id=>[id,mapFeatures(state()||{}).filter(f=>f.properties?.layer===id).length]))}),
  projectFeature:id=>{const f=mapFeatures(state()||{}).find(f=>String(f.id||f.properties?.id)===String(id));if(!map||f?.geometry?.type!=='Point')return null;const p=map.project(f.geometry.coordinates),box=map.getCanvas().getBoundingClientRect();return {x:p.x,y:p.y,clientX:box.left+p.x,clientY:box.top+p.y};},
  inspectPixel:({x,y})=>deckOverlay?.pickObject({x,y,radius:3})?.object||null};

function update() {
  const s = state();
  if (!loaded || switchingStyle || !s) return;
  const features=mapFeatures(s);
  const signature = JSON.stringify(features);
  if (signature !== lastData) {
    lastData = signature;
    for(const id of layerNames)map.getSource(id)?.setData(collection(features.filter(f=>(f.properties?.layer||f.properties?.layer_id)===id)));
  }
  updateDeck(features);
  if(!hadAssets&&(s.network?.assets||[]).length){hadAssets=true;if(s.scope==='mine'&&!requestedBounds)fit();}
  if (lastScope !== s.scope) {
    lastScope = s.scope;lastSelected=null;
    if(requestedBounds)navigateBounds(requestedBounds,activeRegion);
    else if(s.scope==='mine')fit();else worldView();
  }
  if(lastSelected!==s.selectedAsset){
    lastSelected=s.selectedAsset;
    const selected=s.network?.assets?.find(a=>a.key===s.selectedAsset);
    map.setFilter('selected-asset',['==',['get','id'],s.scope==='mine'?(selected?.id||''):'']);
  }
  for(const id of layerNames){map.setLayoutProperty(id,'visibility',layerSettings(id).visible&&deckStatus!=='ready'?'visible':'none');const kind=hazardLayers.includes(id)?'fill':lineLayers.includes(id)?'line':'circle';map.setPaintProperty(id,kind+'-opacity',layerSettings(id).opacity*(kind==='fill'?0.25:1));}
  map.setLayoutProperty('selected-asset','visibility',layerSettings('assets').visible?'visible':'none');
  for(const layer of map.getStyle().layers||[])if(/^railway(?:_|$)/.test(layer.id)){map.setLayoutProperty(layer.id,'visibility',layerSettings('rail').visible?'visible':'none');if(layer.type==='line')map.setPaintProperty(layer.id,'line-opacity',layerSettings('rail').opacity);}
  map.resize();updateLabels();
  if(!fallback)document.getElementById('geometry-status').textContent=(deckStatus==='ready'?'MapLibre + deck.gl / ':'MapLibre / ')+basemap+(deckStatus==='unavailable'?' / native overlays retained':'');
}
function updateLabels(){
  const s=state();if(!loaded||switchingStyle||!s)return;
  const key=JSON.stringify([s.geography?.features?.length,s.network?.assets,s.selectedAsset,s.scope,map.getZoom().toFixed(2),map.getCenter().toArray().map(x=>x.toFixed(2)),document.getElementById('layer-assets').checked]);
  if(key===lastLabelKey)return;lastLabelKey=key;labelMarkers.forEach(marker=>marker.remove());labelMarkers=[];
  if(map.getZoom()<3.8)return;
  const bounds=map.getBounds();let count=0;
  for(const country of basemap==='Natural Earth reference'?(s.geography?.features||[]):[]){
    const geometry=country.geometry,polygons=geometry?.type==='Polygon'?[geometry.coordinates]:geometry?.type==='MultiPolygon'?geometry.coordinates:[];
    let area=0,center;
    for(const polygon of polygons){const ring=polygon[0]||[],xs=ring.map(p=>p[0]),ys=ring.map(p=>p[1]);if(!xs.length)continue;const left=Math.min(...xs),right=Math.max(...xs),bottom=Math.min(...ys),top=Math.max(...ys),size=(right-left)*(top-bottom);if(right-left<180&&size>area){area=size;center=[(left+right)/2,(bottom+top)/2];}}
    if(!center||!bounds.contains(center)||count>=24)continue;
    const element=document.createElement('span');element.className='country-map-label';element.textContent=country.properties?.ADMIN||country.properties?.name||'';element.setAttribute('aria-hidden','true');
    labelMarkers.push(new maplibre.Marker({element}).setLngLat(center).addTo(map));count++;
  }
  if(!document.getElementById('layer-assets').checked)return;
  for(const asset of s.network?.assets||[]){if(!Number.isFinite(asset.lat)||!Number.isFinite(asset.lon))continue;
    const element=document.createElement('button');element.type='button';element.className='asset-map-label';element.textContent=asset.name+(asset.simulated?' / simulated':'');element.setAttribute('aria-label','Inspect '+asset.name+(asset.simulated?', synthetic asset':''));
    element.addEventListener('click',event=>{event.stopPropagation();window.AtlasIQ.setScope('mine',false);window.AtlasIQ.selectAsset(asset.key);});
    labelMarkers.push(new maplibre.Marker({element,anchor:'left',offset:[10,-10]}).setLngLat([asset.lon,asset.lat]).addTo(map));
  }
}
function updateRegionLabel(){
  if(!loaded)return;
  const center=map.getCenter();
  const australia=center.lng>=110&&center.lng<=156&&center.lat<=-9&&center.lat>=-46;
  const name=activeRegion==='world'&&map.getZoom()<3?'Global map':australia?'Australia':activeRegion==='mine'?'Synthetic mining network':'Geographic context';
  const label=document.querySelector('.map-top-label div');
  if(label){label.replaceChildren(document.createTextNode(name));const small=document.createElement('small');small.textContent='Detailed reference basemap · operational coverage varies by source';label.append(small);}
  const meta=document.querySelector('.map-panel .panel-meta');if(meta)meta.textContent=name+' / source coverage shown per layer';
  container.dataset.mapRegion=name;
}
function navigateBounds(value,region=''){
  try{
    let bounds=value;
    if(Array.isArray(bounds))bounds={west:bounds[0][0],south:bounds[0][1],east:bounds[1][0],north:bounds[1][1]};
    const {west,east,south,north}=bounds;
    if(![west,east,south,north].every(Number.isFinite)||west < -180||east>180||south < -90||north>90||south>north) return;
    requestedBounds={west,east,south,north};activeRegion=region;
    if(!loaded||fallback){
      const svg=document.getElementById('operations-map'),width=(east-west)*1000/360,height=(north-south)*500/180;
      if(svg&&width>0&&height>0)svg.setAttribute('viewBox',`${(west+180)*1000/360} ${(90-north)*500/180} ${width} ${height}`);
      return;
    }
    map.setProjection({type:'mercator'});document.getElementById('map-projection').textContent='Globe';
    const pad=west===east&&south===north?0.02:0;
    map.fitBounds([[west-pad,Math.max(-85.05,south-pad)],[east+pad,Math.min(85.05,north+pad)]],{padding:region==='world'?12:45,maxZoom:16,duration:0,pitch:0,bearing:0});
    updateRegionLabel();viewport();
  }catch{/* Invalid coordinates never replace the current map. */}
}
function worldView(){navigateBounds({west:-180,east:180,south:-85,north:85},'world');}
function fit() {
  const points=state()?.network?.assets?.filter(a=>Number.isFinite(a.lat)&&Number.isFinite(a.lon))||[];
  if(!points.length)return;
  const bounds = new maplibre.LngLatBounds();
  if(deckModule?.bbox){const [west,south,east,north]=deckModule.bbox(collection(points.map(a=>feature({type:'Point',coordinates:[a.lon,a.lat]},{}))));bounds.extend([west,south]);bounds.extend([east,north]);}
  else points.forEach(a=>bounds.extend([a.lon,a.lat]));
  requestedBounds=null;activeRegion='mine';map.fitBounds(bounds,{padding:65,maxZoom:8,duration:0});updateRegionLabel();
}
function useVector() {
  if(!loaded)return;
  fallback=false;shell.classList.add('vector-ready');container.dataset.ready='true';
  document.getElementById('map-projection').disabled=false;
  document.getElementById('map-fallback').textContent='SVG';
  document.getElementById('geometry-status').textContent=(deckStatus==='ready'?'MapLibre + deck.gl / ':'MapLibre / ')+basemap;
  map.resize();update();
}
function installOperationalLayers(){
  const reference=referenceStyle();
  for(const id of layerNames)if(!map.getSource(id))map.addSource(id,reference.sources[id]);
  for(const layer of reference.layers.filter(layer=>!['ocean','countries'].includes(layer.id)))if(!map.getLayer(layer.id))map.addLayer(layer);
  lastData='';lastSelected=null;
}
function switchBasemap(style,name){
  if(switchingStyle)return;
  switchingStyle=true;
  const generation=++styleGeneration,projection=map.getProjection()?.type||'mercator';++deckGeneration;
  const deadline=setTimeout(()=>{if(generation!==styleGeneration||!switchingStyle)return;switchingStyle=false;if(name==='OpenFreeMap dark')restoreReference();else showFallback('Basemap unavailable / SVG reference retained');},12000);
  const overlay=deckOverlay;deckOverlay=null;deckStatus='loading';
  try{if(overlay)map.removeControl(overlay);}catch{/* Reset can continue with native sources. */}
  basemap=name;
  map.once('style.load',()=>{
    if(generation!==styleGeneration)return;clearTimeout(deadline);
    switchingStyle=false;installOperationalLayers();map.setProjection({type:projection});useVector();viewport();installDeck();
    window.dispatchEvent(new CustomEvent('atlasiq:map-basemap',{detail:{name:basemap,status:name==='OpenFreeMap dark'?'remote':'reference',attribution:name==='OpenFreeMap dark'?'OpenFreeMap · © OpenMapTiles · © OpenStreetMap contributors':'Natural Earth public domain'}}));
  });
  map.setStyle(style,{diff:false});
}
function restoreReference(){
  if(switchingStyle)return;
  switchBasemap(referenceStyle(),'Natural Earth reference');
}
async function upgradeBasemap(){
  const abort=new AbortController(),timer=setTimeout(()=>abort.abort(),10000);
  try{
    const response=await fetch('https://tiles.openfreemap.org/styles/dark',{signal:abort.signal,credentials:'omit',referrerPolicy:'no-referrer'});
    if(!response.ok)throw new Error('Basemap unavailable');
    const style=await response.json();if(style.version!==8||!style.sources||!Array.isArray(style.layers))throw new Error('Invalid style');
    // Atlas palette keeps local streets, buildings and labels readable at
    // Australian city zooms; provider geometry and attribution stay intact.
    for(const layer of style.layers){
      layer.paint={...layer.paint};
      if(layer.type==='background')layer.paint['background-color']='#0c1420';
      if(layer.type==='symbol'&&layer.layout?.['text-field'])Object.assign(layer.paint,{'text-color':'#b8c7d5','text-halo-color':'#0b121c','text-halo-width':1.1});
      if(layer.type==='fill'&&layer['source-layer']==='building')Object.assign(layer.paint,{'fill-color':'#304252','fill-opacity':0.72});
      if(layer.type==='fill'&&layer['source-layer']==='water')layer.paint['fill-color']='#102735';
      if(layer.type==='line'&&layer['source-layer']==='transportation')layer.paint['line-color']='#526477';
    }
    switchBasemap(style,'OpenFreeMap dark');
  }catch{basemap='Natural Earth reference';update();}finally{clearTimeout(timer);}
}

function referenceStyle(){const style={version:8,projection:{type:'mercator'},sources:{countries:{type:'geojson',data:'/assets/mining-world.geojson'},assets:{type:'geojson',data:empty()},routes:{type:'geojson',data:empty()},events:{type:'geojson',data:empty()},weather:{type:'geojson',data:empty()}},
      layers:[{id:'ocean',type:'background',paint:{'background-color':'#0b1522'}},{id:'countries',type:'fill',source:'countries',paint:{'fill-color':'#1b2937','fill-outline-color':'#3e5369'}},{id:'weather',type:'circle',source:'weather',paint:{'circle-radius':9,'circle-color':'#5c8dff','circle-opacity':0.6}},{id:'routes',type:'line',source:'routes',paint:{'line-color':'#e4b65d','line-width':2,'line-dasharray':[3,2]}},{id:'selected-asset',type:'circle',source:'assets',filter:['==',['get','id'],''],paint:{'circle-radius':15,'circle-color':'#5c8dff','circle-opacity':0.2,'circle-stroke-color':'#5c8dff','circle-stroke-width':2}},{id:'assets',type:'circle',source:'assets',paint:{'circle-radius':6,'circle-color':['case',['==',['get','key'],'mine'],'#e4b65d','#36b5d9'],'circle-stroke-color':'#e5edf5','circle-stroke-width':1.5}},{id:'events',type:'circle',source:'events',paint:{'circle-radius':5,'circle-color':['case',['==',['coalesce',['get','status'],['get','health']],'current'],'#f39a46','#637488'],'circle-stroke-color':'#e5edf5','circle-stroke-width':1}}] };
  const palette={floods:'#34a3e0',fires:'#eb6f3a',cyclones:'#b571e0'};
  for(const id of [...hazardLayers,'roads','aircraft','news'])style.sources[id]={type:'geojson',data:empty()};
  const polygons=hazardLayers.map(id=>({id,type:'fill',source:id,paint:{'fill-color':palette[id],'fill-outline-color':palette[id],'fill-opacity':0.25}}));
  style.layers.splice(2,0,...polygons,{id:'roads',type:'line',source:'roads',paint:{'line-color':'#f59742','line-width':3}});
  style.layers.push({id:'aircraft',type:'circle',source:'aircraft',paint:{'circle-color':'#e2ace8','circle-radius':5,'circle-stroke-color':'#e5edf5','circle-stroke-width':1}});
  style.layers.push({id:'news',type:'circle',source:'news',paint:{'circle-color':'#97c397','circle-radius':4,'circle-opacity':0.8}});
  return style;
}
async function init() {
  if(!container)return;
  try {
    map = new maplibre.Map({container,renderWorldCopies:false,attributionControl:{customAttribution:'Natural Earth · Synthetic assets · <a href="https://www.gdacs.org/" target="_blank" rel="noopener noreferrer">GDACS</a> · <a href="https://eonet.gsfc.nasa.gov/" target="_blank" rel="noopener noreferrer">NASA EONET</a> · <a href="https://www.adsb.lol/" target="_blank" rel="noopener noreferrer">ADSB.lol ODbL</a> · <a href="https://www.mainroads.wa.gov.au/" target="_blank" rel="noopener noreferrer">Main Roads WA CC BY</a> · Victoria warnings (local research)' },center:[0,13],zoom:1.3,
      style:referenceStyle()});
    map.addControl(new maplibre.NavigationControl({showZoom:false,showCompass:true,visualizePitch:true}),'top-right');
    map.addControl(new maplibre.ScaleControl({unit:'metric'}),'bottom-right');
    map.once('load',()=>{loaded=true;useVector();viewport();installDeck();upgradeBasemap();window.dispatchEvent(new CustomEvent('atlasiq:map-ready'));});
    map.on('error',event=>{if(basemap==='OpenFreeMap dark'&&!switchingStyle)restoreReference();else if(!loaded)showFallback('Vector map unavailable / 2D reference retained');});
    map.on('webglcontextlost',()=>showFallback('Graphics connection lost / 2D reference retained'));
    map.on('click','assets',event=>{const key=event.features?.[0]?.properties?.key;if(key){window.AtlasIQ.setScope('mine',false);window.AtlasIQ.selectAsset(key);}});
    map.on('click','events',event=>{const id=event.features?.[0]?.properties?.id;if(id)window.dispatchEvent(new CustomEvent('atlasiq:source',{detail:{eventId:id}}));});
    map.on('mouseenter','assets',()=>map.getCanvas().style.cursor='pointer');
    map.on('mouseleave','assets',()=>map.getCanvas().style.cursor='');
    map.on('moveend',()=>{updateLabels();updateRegionLabel();viewport();});
    map.on('mousemove',event=>{document.getElementById('map-coordinates').textContent=`${event.lngLat.lat.toFixed(3)}°, ${event.lngLat.lng.toFixed(3)}° · Reference map`;});
    new ResizeObserver(()=>map.resize()).observe(shell);
    setTimeout(()=>{if(!loaded)showFallback('Vector map did not initialize / use 2D reference');},15000);
  } catch { showFallback('WebGL unavailable / 2D reference retained'); }
}
function control(id,action){document.getElementById(id)?.addEventListener('click',event=>{if(loaded&&!fallback){event.stopImmediatePropagation();action();}},{capture:true});}
control('map-in',()=>map.zoomIn({duration:0}));control('map-out',()=>map.zoomOut({duration:0}));control('map-fit',fit);
control('map-world',worldView);
document.getElementById('map-projection')?.addEventListener('click',()=>{if(!loaded||fallback)return;const globe=map.getProjection().type!=='globe';map.setProjection({type:globe?'globe':'mercator'});document.getElementById('map-projection').textContent=globe?'2D':'Globe';update();viewport();});
document.getElementById('map-fallback')?.addEventListener('click',()=>{if(fallback)useVector();else showFallback('2D accessible reference / keyboard and asset list available');});
window.addEventListener('atlasiq:state',update);
init();
}
