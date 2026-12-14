'use strict';
/* Fictional in-memory workflow. No APIs, provider calls, permits or driver delivery. */
(function(root){
 const routes=[{id:'ridge',name:'Demo Ridge Detour',weight:44,height:4.8,hours:10,cost:3600},{id:'bridge',name:'Demo Old Bridge',weight:30,height:4.2,hours:8,cost:1800}];
 const initial=()=>({weight:41,height:4.5,blocked:false,selected:null,stage:'watching',document:'',events:[]});
 const compatible=(route,state)=>Number.isFinite(state.weight)&&state.weight>0&&Number.isFinite(state.height)&&state.height>0&&state.weight<=route.weight&&state.height<=route.height;
 function transition(state,action,value){
  const s={...state,events:[...state.events]};
  function event(message){s.events.push(message);}
  if(action==='vehicle'){
   s.weight=Number(value.weight);s.height=Number(value.height);s.selected=null;s.stage=s.blocked?'blocked':'watching';s.document='';event('Vehicle changed. Selection, approval and mock notification cleared.');return s;
  }
  if(action==='block'){s.blocked=true;s.selected=null;s.stage='blocked';s.document='';event('Simulation: Demo River Road blocked; delayed arrival at 18 hours.');return s;}
  const route=routes.find(r=>r.id===(action==='select'?value:s.selected));
  if(action==='select'){
   if(!s.blocked||!route||!compatible(route,s))throw Error('Choose a compatible fictional detour after the simulated blockage.');
   s.selected=route.id;s.stage='selected';s.document='';event('Simulation: selected '+route.name+'. No real route assessment.');return s;
  }
  if(!s.blocked||!route||!compatible(route,s))throw Error('A compatible fictional route must be selected first.');
  if(action==='draft'){
   if(!['selected','refused'].includes(s.stage))throw Error('Select a route before preparing a new draft.');
   s.stage='draft';s.document='SIMULATED APPLICATION — NOT A PERMIT\nFictional vehicle DEMO-07\nLoaded weight: '+s.weight+' t; height: '+s.height+' m\nRequested route: '+route.name+'\nReason: fictional blockage on Demo River Road\nAuthority: DEMO AUTHORITY (not a real organisation)\nStatus: draft for demonstration; not submitted\nThis document gives no road-access permission.';event('Simulation: prepared draft application. Nothing submitted.');return s;
  }
  if(action==='approve'||action==='reject'){
   if(s.stage!=='draft')throw Error('Prepare a draft application before the simulated authority decision.');
   s.stage=action==='approve'?'approved':'refused';s.document+='\n\nSIMULATED AUTHORITY DECISION: '+(action==='approve'?'APPROVED FOR DEMO ONLY':'REFUSED FOR DEMO')+'\nNo authority was contacted. No valid permit was issued.';event('Simulation: authority decision '+s.stage+'.');return s;
  }
  if(action==='notify'){
   if(s.stage!=='approved')throw Error('Mock notification requires simulated approval first.');
   s.stage='notified';s.document+='\n\nMOCK DRIVER NOTIFICATION — NOT SENT\nDEMO-07: proposed fictional route '+route.name+'.\nNo real dispatch or road instruction. All route and access facts are invented.';event('Simulation: mock notification created locally. No message sent.');return s;
  }
  throw Error('Unknown demo action.');
 }
 const api={routes,initial,compatible,transition};if(typeof module!=='undefined'&&module.exports)module.exports=api;
 if(typeof document==='undefined')return;
 let state=initial();const $=id=>document.getElementById(id);
 function act(a,v){try{state=transition(state,a,v);render();}catch(e){$('summary').textContent=e.message;}}
 function render(){
  $('weight').value=Number.isFinite(state.weight)?state.weight:'';$('height').value=Number.isFinite(state.height)?state.height:'';
  $('summary').textContent=({watching:'Waiting for you to simulate the blockage.',blocked:'Simulated blockage detected. Compare the fictional detours.',selected:'Detour selected. Prepare the draft application.',draft:'Draft ready. Choose a simulated authority decision.',approved:'Demo approval recorded. You can create a mock driver notification.',refused:'Demo refusal recorded. Review the route or prepare a revised draft.',notified:'Mock notification created. Nothing was sent.'})[state.stage];
  $('detect').disabled=state.blocked;$('block-symbol').textContent=state.blocked?'BLOCKED':'';
  $('routes').replaceChildren();
  if(state.blocked)routes.forEach(r=>{const row=document.createElement('div');row.className='route'+(state.selected===r.id?' selected':'');const info=document.createElement('div');const strong=document.createElement('strong');strong.textContent=r.name;const detail=document.createElement('span');detail.textContent=r.hours+'h arrival · '+r.weight+'t / '+r.height+'m limits · A$'+r.cost.toLocaleString()+' extra (all fictional)';const reason=document.createElement('span');reason.textContent=compatible(r,state)?'Fits the example dimensions only; not real access clearance.':'Ineligible: example weight or height limit exceeded / invalid input.';info.append(strong,detail,reason);const b=document.createElement('button');b.textContent=state.selected===r.id?'Selected':'Select';b.disabled=!compatible(r,state);b.addEventListener('click',()=>act('select',r.id));row.append(info,b);$('routes').append(row);});
  const route=routes.find(r=>r.id===state.selected);$('comparison').textContent=route?'Example arrival: '+route.hours+'h vs 12h fuel remaining. '+(route.hours<=12?'No modelled fuel gap in this scenario.':'Possible fuel gap.')+' Original delayed arrival:18h → 6h modelled gap. Costs and timing are assumptions.':state.blocked?'Original delayed arrival:18h. With 12h fuel remaining, the example has a 6h gap. Confirm an eligible detour.':'';
  $('draft').disabled=!['selected','refused'].includes(state.stage);$('approve').disabled=state.stage!=='draft';$('reject').disabled=state.stage!=='draft';$('notify').disabled=state.stage!=='approved';$('document').textContent=state.document;$('download').hidden=!state.document;
  $('events').replaceChildren();state.events.forEach(e=>{const li=document.createElement('li');li.textContent=e;$('events').append(li);});
 }
 $('detect').addEventListener('click',()=>act('block'));['draft','approve','reject','notify'].forEach(a=>$(a).addEventListener('click',()=>act(a)));['weight','height'].forEach(id=>$(id).addEventListener('change',()=>act('vehicle',{weight:$('weight').value,height:$('height').value})));$('reset').addEventListener('click',()=>{state=initial();render();});
 $('download').addEventListener('click',()=>{const blob=new Blob([state.document+'\n\nSIMULATION EVENT LOG\n'+state.events.join('\n')],{type:'text/plain'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='AtlasIQ-FICTIONAL-reroute-record.txt';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});render();
})(typeof globalThis!=='undefined'?globalThis:this);
