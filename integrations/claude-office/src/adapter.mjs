const DESKS={
  'chief-of-staff':{x:61,y:42},'atlas-prime':{x:49,y:43},sentinel:{x:39,y:52},vanguard:{x:48,y:59},
  navigator:{x:24,y:66},supply:{x:34,y:68},quant:{x:55,y:72},oracle:{x:64,y:81},resolve:{x:70,y:69},auditor:{x:40,y:77}
};
const PALETTES=['#e4b65d','#80b4da','#59cba7','#b7a2df','#71b8dd','#d7b37e','#e5b65a','#bca5e3','#dc9b8d','#9dc7b4'];
export function roleId(value){return String(value||'').toLowerCase().replaceAll('_','-').replace(/\s+/g,'-').replace(/^chief$/,'chief-of-staff').replace(/^prime$/,'atlas-prime');}
export function availableCases(value){return Array.isArray(value)?value:Array.isArray(value?.cases)?value.cases:Array.isArray(value?.items)?value.items:[];}
export function caseId(value){return value?.id||value?.investigation_id||value?.case_id||'';}
export function officeAgents(state){
 return (state?.agents||[]).filter(a=>a.supported!==false&&a.kind!=='unavailable').map((a,i)=>{
  const identity=roleId(a.id||a.name),desk=DESKS[identity]||{x:45+(i%4)*6,y:55+Math.floor(i/4)*9};
  const working=['working','running','under_review'].includes(a.status);
  const stage=a.task_state||a.task?.state||a.task?.status||a.status;
  const assigned=stage==='assigned'||stage==='revision_requested';
  const reviewing=working&&(/chief|auditor/.test(identity)||stage==='under_review');
  const target=reviewing?{x:desk.x-2,y:desk.y+3}:working?{x:desk.x+.8,y:desk.y-.7}:assigned?{x:desk.x-1.5,y:desk.y+1}:desk;
  return {...a,identity,role:identity==='chief-of-staff'?'boss':identity==='auditor'?'code-reviewer':identity==='atlas-prime'?'assistant':identity,state:working?'working':'idle',active:working||assigned,
   deskPosition:desk,position:target,color:PALETTES[i%PALETTES.length],stage,
   label:a.name||a.id,activity:a.activity||a.detail||a.task?.objective||'No active assignment'};
 });
}
export function snapshotDelay(state,hidden){return hidden?30000:(state?.agents||[]).some(a=>['working','running','under_review'].includes(a.status))?1000:4000;}
export function safeURL(value){try{const url=new URL(value);return ['http:','https:'].includes(url.protocol)&&!url.username&&!url.password;}catch{return false;}}
export function progressCounts(value){
 const requirements=Array.isArray(value?.requirements)?value.requirements:[];
 return {total:requirements.length,answered:requirements.filter(r=>['answered','completed','satisfied'].includes(r.status)).length,blocked:requirements.filter(r=>['blocked','waiting_for_evidence','needs_human_input'].includes(r.status)).length};
}
export function selectedEvents(events,id){return (Array.isArray(events)?events:[]).filter(e=>!id||[e.investigation_id,e.case_id,e.run_id].includes(id));}
export function motionAllowed(previous,next,disconnected=false,reduced=false){return !disconnected&&!reduced&&!['paused','cancelled','blocked','budget_blocked','capped','failed'].includes(next?.stage||next?.status)&&Boolean(next?.active||next?.motionEvent||((previous?.active||previous?.motionEvent)&&['completed','idle'].includes(next?.status)));}
export function nextSubmissionIntent(previous,brief,scope,allowPaid,createId=()=>crypto.randomUUID()){
 const fingerprint=JSON.stringify({brief:brief.trim(),scope,allow_paid:allowPaid});
 return previous?.fingerprint===fingerprint?previous:{fingerprint,key:createId()};
}
export function cachedInputPayload(scope,assessmentId){
 const result={refresh_cached_evidence:true};
 if(scope==='mine'&&String(assessmentId||'').trim())result.assessment_id=String(assessmentId).trim();
 return result;
}
export function recentHandoffs(rows,seen,asOf){
 const at=Date.parse(asOf||'');
 if(!Number.isFinite(at))return {};
 const result={};
 for(const event of Array.isArray(rows)?rows:[]){
  const kind=event.event||event.stage;
  if(seen.has(String(event.id))||!['task_started','task_completed','revision_requested','review_started','review_completed','task_assigned'].includes(kind))continue;
  const age=at-Date.parse(event.at||event.created_at||'');
  if(!Number.isFinite(age)||age<0||age>30000)continue;
  const identity=roleId(['revision_requested','task_assigned'].includes(kind)?event.role||event.actor:event.actor||event.role);
  result[identity]={...event,label:'Recorded '+String(kind).replace(/_/g,' '),identity};
 }
 return result;
}
export function officeMotionEnabled(systemReduced,override){return typeof override==='boolean'?override:!systemReduced;}
