import React, {useEffect, useRef, useState} from 'react';
import Character from '../vendor/src/components/Character';
import type {Agent} from '../vendor/src/types';
import {motionAllowed} from './adapter.mjs';

export default function OfficeCharacter({agent,selected,halted,motionEnabled,onSelect}:{agent:any;selected:boolean;halted:boolean;motionEnabled:boolean;onSelect:(id:string)=>void}) {
 const [position,setPosition]=useState(agent.position),[walking,setWalking]=useState(false);
 const current=useRef(agent.position),previous=useRef(agent);
 useEffect(()=>{
  let frame=0,closed=false;
  const start=current.current,target=agent.position,old=previous.current;
  previous.current=agent;
  if(halted){setWalking(false);return;}
  const delta=Math.hypot(target.x-start.x,target.y-start.y);
  const reduced=!motionEnabled;
  if(delta<.01||!motionAllowed(old,agent,false,reduced)){current.current=target;setPosition(target);setWalking(false);return;}
  const began=performance.now(),duration=Math.min(1600,700+delta*55);
  setWalking(true);
  function tick(now:number){
   if(closed)return;
   const ratio=Math.min(1,(now-began)/duration),eased=ratio*ratio*(3-2*ratio);
   const next={x:start.x+(target.x-start.x)*eased,y:start.y+(target.y-start.y)*eased};
   current.current=next;setPosition(next);
   if(ratio<1)frame=requestAnimationFrame(tick);else setWalking(false);
  }
  frame=requestAnimationFrame(tick);
  return()=>{closed=true;cancelAnimationFrame(frame);};
 },[agent.position.x,agent.position.y,agent.status,agent.stage,halted,motionEnabled]);
 const state=halted?'idle':walking?'walking-to-desk':agent.state;
 return <div className={'office-role role-'+agent.identity} style={{'--role-color':agent.color} as React.CSSProperties}>
  <Character agent={{...agent,position,targetPosition:agent.position,deskPosition:agent.deskPosition,type:'subagent',state,room:'main-office',assignedRoom:'main-office',hiredAt:0,emoji:'',spriteFacing:'front-left',statusText:agent.activity} as Agent}
    zIndex={120+Math.round(position.y)} idleDurationMs={0} isTyping={!halted&&agent.state==='working'} inspected={selected} onClick={onSelect}/>
  <button className={'character-name'+(selected?' selected':'')} style={{left:position.x+'%',top:position.y+'%'}} onClick={()=>onSelect(agent.id)} title={agent.activity}>
   <strong>{agent.name}</strong><small>{halted?'Unconfirmed':agent.motionEvent||walking&&!agent.active?'Recorded handoff':String(agent.status||'unknown').replace(/_/g,' ')}</small>
  </button>
 </div>;
}
