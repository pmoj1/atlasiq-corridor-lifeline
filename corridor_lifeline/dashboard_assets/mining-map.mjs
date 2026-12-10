import * as maplibre from './vendor/maplibre-gl.mjs';

// One self-hosted GPU renderer; the original SVG remains the no-WebGL fallback.
maplibre.setWorkerUrl('/assets/vendor/maplibre-gl-worker.mjs');
maplibre.setWorkerCount(1);
const container = document.getElementById('maplibre-canvas');
const shell = document.getElementById('map-shell');
let map, loaded = false, fallback = false, lastData = '', lastScope, lastSelected, hadAssets=false;
let labelMarkers=[],lastLabelKey='';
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
function update() {
  const s = state();
  if (!loaded || !s) return;
  const signature = JSON.stringify([s.network?.assets,s.network?.routes,s.evidence]);
  if (signature !== lastData) {
    lastData = signature;
    map.getSource('assets').setData(collection((s.network?.assets||[]).filter(a=>Number.isFinite(a.lat)&&Number.isFinite(a.lon)).map(a=>feature({type:'Point',coordinates:[a.lon,a.lat]},{id:a.id,key:a.key,name:a.name,simulated:a.simulated}))));
    map.getSource('routes').setData(collection((s.network?.routes||[]).filter(r=>Array.isArray(r.coordinates)&&r.coordinates.length>1).map(r=>feature({type:'LineString',coordinates:r.coordinates},{id:r.id,name:r.name,simulated:r.simulated}))));
    map.getSource('events').setData(collection((s.evidence||[]).filter(e=>Number.isFinite(e.lat)&&Number.isFinite(e.lon)).map(e=>feature({type:'Point',coordinates:[e.lon,e.lat]},{id:e.id,title:e.title,observed_at:e.observed_at,health:e.health}))));
  }
  if(!hadAssets&&(s.network?.assets||[]).length){hadAssets=true;if(s.scope==='mine')fit();}
  if (lastScope !== s.scope) {
    lastScope = s.scope;lastSelected=null;
    if (s.scope === 'mine') fit(); else map.jumpTo({center:[0,13],zoom:1.3,pitch:0,bearing:0});
  }
  if(lastSelected!==s.selectedAsset){
    lastSelected=s.selectedAsset;
    const selected=s.network?.assets?.find(a=>a.key===s.selectedAsset);
    map.setFilter('selected-asset',['==',['get','id'],s.scope==='mine'?(selected?.id||''):'']);
  }
  [['layer-assets','assets'],['layer-assets','selected-asset'],['layer-corridor','routes'],['layer-context','events']].forEach(([control,layer])=>map.setLayoutProperty(layer,'visibility',document.getElementById(control).checked?'visible':'none'));
  map.resize();updateLabels();
}
function updateLabels(){
  const s=state();if(!loaded||!s)return;
  const key=JSON.stringify([s.geography?.features?.length,s.network?.assets,s.selectedAsset,s.scope,map.getZoom().toFixed(2),map.getCenter().toArray().map(x=>x.toFixed(2)),document.getElementById('layer-assets').checked]);
  if(key===lastLabelKey)return;lastLabelKey=key;labelMarkers.forEach(marker=>marker.remove());labelMarkers=[];
  if(map.getZoom()<3.8)return;
  const bounds=map.getBounds();let count=0;
  for(const country of s.geography?.features||[]){
    const geometry=country.geometry,polygons=geometry?.type==='Polygon'?[geometry.coordinates]:geometry?.type==='MultiPolygon'?geometry.coordinates:[];
    let area=0,center;
    for(const polygon of polygons){const ring=polygon[0]||[],xs=ring.map(p=>p[0]),ys=ring.map(p=>p[1]);if(!xs.length)continue;const left=Math.min(...xs),right=Math.max(...xs),bottom=Math.min(...ys),top=Math.max(...ys),size=(right-left)*(top-bottom);if(right-left<180&&size>area){area=size;center=[(left+right)/2,(bottom+top)/2];}}
    if(!center||!bounds.contains(center)||count>=24)continue;
    const element=document.createElement('span');element.className='country-map-label';element.textContent=country.properties?.ADMIN||country.properties?.name||'';element.setAttribute('aria-hidden','true');
    labelMarkers.push(new maplibre.Marker({element}).setLngLat(center).addTo(map));count++;
  }
  if(!document.getElementById('layer-assets').checked)return;
  for(const asset of s.network?.assets||[]){if(!Number.isFinite(asset.lat)||!Number.isFinite(asset.lon))continue;
    const element=document.createElement('button');element.type='button';element.className='asset-map-label';element.textContent=asset.name+' / simulated';element.setAttribute('aria-label','Inspect '+asset.name+', synthetic asset');
    element.addEventListener('click',event=>{event.stopPropagation();window.AtlasIQ.setScope('mine',false);window.AtlasIQ.selectAsset(asset.key);});
    labelMarkers.push(new maplibre.Marker({element,anchor:'left',offset:[10,-10]}).setLngLat([asset.lon,asset.lat]).addTo(map));
  }
}
function fit() {
  const points=state()?.network?.assets?.filter(a=>Number.isFinite(a.lat)&&Number.isFinite(a.lon))||[];
  if(!points.length)return;
  const bounds = new maplibre.LngLatBounds();points.forEach(a=>bounds.extend([a.lon,a.lat]));
  map.fitBounds(bounds,{padding:65,maxZoom:6,duration:0});
}
function useVector() {
  if(!loaded)return;
  fallback=false;shell.classList.add('vector-ready');container.dataset.ready='true';
  document.getElementById('map-projection').disabled=false;
  document.getElementById('map-fallback').textContent='SVG';
  document.getElementById('geometry-status').textContent='MapLibre / Natural Earth reference';
  map.resize();update();
}
async function init() {
  if(!container)return;
  try {
    map = new maplibre.Map({container,attributionControl:{customAttribution:'Natural Earth public-domain geography · Synthetic operations'},center:[0,13],zoom:1.3,
      style:{version:8,projection:{type:'mercator'},sources:{countries:{type:'geojson',data:'/assets/mining-world.geojson'},assets:{type:'geojson',data:empty()},routes:{type:'geojson',data:empty()},events:{type:'geojson',data:empty()}},
      layers:[{id:'ocean',type:'background',paint:{'background-color':'#0b1522'}},{id:'countries',type:'fill',source:'countries',paint:{'fill-color':'#1b2937','fill-outline-color':'#3e5369'}},{id:'routes',type:'line',source:'routes',paint:{'line-color':'#e4b65d','line-width':2,'line-dasharray':[3,2]}},{id:'selected-asset',type:'circle',source:'assets',filter:['==',['get','id'],''],paint:{'circle-radius':15,'circle-color':'#5c8dff','circle-opacity':0.2,'circle-stroke-color':'#5c8dff','circle-stroke-width':2}},{id:'assets',type:'circle',source:'assets',paint:{'circle-radius':6,'circle-color':['case',['==',['get','key'],'mine'],'#e4b65d','#36b5d9'],'circle-stroke-color':'#e5edf5','circle-stroke-width':1.5}},{id:'events',type:'circle',source:'events',paint:{'circle-radius':5,'circle-color':['case',['==',['get','health'],'current'],'#f39a46','#637488'],'circle-stroke-color':'#e5edf5','circle-stroke-width':1}}]}});
    map.addControl(new maplibre.NavigationControl({showZoom:false,showCompass:true,visualizePitch:true}),'top-right');
    map.addControl(new maplibre.ScaleControl({unit:'metric'}),'bottom-right');
    map.once('load',()=>{loaded=true;useVector();});
    map.on('error',()=>{if(!loaded)showFallback('Vector map unavailable / 2D reference retained');});
    map.on('webglcontextlost',()=>showFallback('Graphics connection lost / 2D reference retained'));
    map.on('click','assets',event=>{const key=event.features?.[0]?.properties?.key;if(key){window.AtlasIQ.setScope('mine',false);window.AtlasIQ.selectAsset(key);}});
    map.on('click','events',event=>{const id=event.features?.[0]?.properties?.id;if(id)window.dispatchEvent(new CustomEvent('atlasiq:source',{detail:{eventId:id}}));});
    map.on('mouseenter','assets',()=>map.getCanvas().style.cursor='pointer');
    map.on('mouseleave','assets',()=>map.getCanvas().style.cursor='');
    map.on('moveend',updateLabels);
    map.on('mousemove',event=>{document.getElementById('map-coordinates').textContent=`${event.lngLat.lat.toFixed(3)}°, ${event.lngLat.lng.toFixed(3)}° · Reference map`;});
    new ResizeObserver(()=>map.resize()).observe(shell);
    setTimeout(()=>{if(!loaded)showFallback('Vector map did not initialize / use 2D reference');},15000);
  } catch { showFallback('WebGL unavailable / 2D reference retained'); }
}
function control(id,action){document.getElementById(id)?.addEventListener('click',event=>{if(loaded&&!fallback){event.stopImmediatePropagation();action();}},{capture:true});}
control('map-in',()=>map.zoomIn({duration:0}));control('map-out',()=>map.zoomOut({duration:0}));control('map-fit',fit);
control('map-world',()=>map.jumpTo({center:[0,13],zoom:1.3,pitch:0,bearing:0}));
document.getElementById('map-projection')?.addEventListener('click',()=>{if(!loaded||fallback)return;const globe=map.getProjection().type!=='globe';map.setProjection({type:globe?'globe':'mercator'});document.getElementById('map-projection').textContent=globe?'2D':'Globe';});
document.getElementById('map-fallback')?.addEventListener('click',()=>{if(fallback)useVector();else showFallback('2D accessible reference / keyboard and asset list available');});
window.addEventListener('atlasiq:state',update);
init();
