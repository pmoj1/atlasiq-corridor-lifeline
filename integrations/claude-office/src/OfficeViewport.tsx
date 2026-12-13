import React,{useEffect,useRef,useState} from 'react';
const WORLD_WIDTH=1000,WORLD_HEIGHT=1000*1126/1508;

/** Keep artwork and interactive actors aligned while adapting to the actual window. */
export default function OfficeViewport({children}:{children:React.ReactNode}){
 const viewport=useRef<HTMLDivElement>(null);
 const [bounds,setBounds]=useState({width:1000,height:560});
 useEffect(()=>{
  const element=viewport.current;if(!element)return;
  const measure=()=>{
   const top=element.getBoundingClientRect().top;
   const next={width:element.clientWidth,height:Math.max(180,window.innerHeight-Math.max(0,top)-24)};
   setBounds(previous=>previous.width===next.width&&previous.height===next.height?previous:next);
  };
  const observer=new ResizeObserver(measure);observer.observe(element);
  window.addEventListener('resize',measure);measure();
  return()=>{observer.disconnect();window.removeEventListener('resize',measure);};
 },[]);
 const scale=Math.min(bounds.width/WORLD_WIDTH,bounds.height/WORLD_HEIGHT);
 return <div className="office-viewport" ref={viewport} style={{height:WORLD_HEIGHT*scale}} aria-label="Agent office scene. Select a character to inspect their work.">
  <div className="office-world" style={{width:WORLD_WIDTH,height:WORLD_HEIGHT,left:Math.max(0,(bounds.width-WORLD_WIDTH*scale)/2),transform:`scale(${scale})`}}>{children}</div>
 </div>;
}
