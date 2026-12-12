import React,{useEffect,useRef,useState} from 'react';
const WORLD_WIDTH=1000,WORLD_HEIGHT=1000*1126/1508;
export default function OfficeViewport({children,agents,onSelect}:{children:React.ReactNode;agents:any[];onSelect:(id:string)=>void}){
 const viewport=useRef<HTMLDivElement>(null);
 const [bounds,setBounds]=useState({width:1000,height:560}),[zoom,setZoom]=useState<number|null>(null);
 useEffect(()=>{
  const element=viewport.current;if(!element)return;
  const measure=()=>{const top=element.getBoundingClientRect().top;setBounds({width:element.clientWidth,height:Math.max(260,Math.min(650,window.innerHeight-Math.max(0,top)-28))});};
  const observer=new ResizeObserver(measure);observer.observe(element);window.addEventListener('resize',measure);measure();
  return()=>{observer.disconnect();window.removeEventListener('resize',measure);};
 },[]);
 const fit=Math.min(1,bounds.width/WORLD_WIDTH,bounds.height/WORLD_HEIGHT),scale=zoom??fit;
 const change=(delta:number)=>setZoom(Math.max(.25,Math.min(1.6,Math.round((scale+delta)*100)/100)));
 return <div className="office-viewport-shell">
  <div className="office-view-controls"><div role="group" aria-label="Office zoom"><button type="button" onClick={()=>{setZoom(null);viewport.current?.scrollTo({left:0,top:0,behavior:'auto'});}} aria-pressed={zoom===null}>Fit</button><button type="button" aria-label="Zoom out office" disabled={scale<=.25} onClick={()=>change(-.15)}>−</button><span aria-live="polite">{Math.round(scale*100)}%</span><button type="button" aria-label="Zoom in office" disabled={scale>=1.6} onClick={()=>change(.15)}>+</button></div><label><span className="office-picker-label">Inspect agent</span><select aria-label="Inspect an agent" value="" onChange={event=>{if(event.target.value)onSelect(event.target.value);}}><option value="">Choose agent…</option>{agents.map(agent=><option key={agent.id} value={agent.id}>{agent.name} · {String(agent.status||'unknown').replace(/_/g,' ')}</option>)}</select></label></div>
  <div className="office-viewport" ref={viewport} style={{height:Math.min(bounds.height,WORLD_HEIGHT*scale)}} aria-label="Agent office scene. Use zoom controls to enlarge, then scroll to explore.">
   <div className="office-scaled-bounds" style={{width:Math.max(bounds.width,WORLD_WIDTH*scale),height:WORLD_HEIGHT*scale}}><div className="office-world" style={{width:WORLD_WIDTH,height:WORLD_HEIGHT,left:Math.max(0,(bounds.width-WORLD_WIDTH*scale)/2),transform:`scale(${scale})`}}>{children}</div></div>
  </div>
 </div>;
}
