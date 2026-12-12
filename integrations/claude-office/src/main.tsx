import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import FurnitureRenderer from '../vendor/src/components/FurnitureRenderer';
import {ROOMS} from '../vendor/src/rooms';
import OfficeCharacter from './OfficeCharacter';
import {officeAgents, snapshotDelay, safeURL, availableCases, caseId, progressCounts, roleId, nextSubmissionIntent, cachedInputPayload, recentHandoffs, officeMotionEnabled} from './adapter.mjs';
import '../vendor/src/styles/office.css';
import './office.css';
import Workspace from './Workspace';
import './minimal.css';
import './glass.css';
import {workspaceRoute} from './minimal-model.mjs';

const furniture=ROOMS['main-office'].furniture.filter(item=>item.type!=='hotspot').map(item=>({...item,interactive:false,state:item.type==='coffee-machine'?'off':item.state}));
const when=(value:any)=>value?new Date(value).toLocaleString('en-AU',{timeZone:'Australia/Perth',hour12:false})+' AWST':'Unknown';
const label=(value:any)=>String(value??'Unknown').replace(/_/g,' ');
const terminal=new Set(['completed','completed_with_limitations','cancelled','failed']);
const content=(value:any)=>typeof value==='string'?value:JSON.stringify(value,null,2);

async function api(path:string,body?:any) {
 const token=document.querySelector<HTMLMetaElement>('meta[name="atlasiq-token"]')?.content||'';
 const response=await fetch(path,{credentials:'same-origin',signal:AbortSignal.timeout(15000),...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-AtlasIQ-Token':token},body:JSON.stringify(body)})});
 const result=await response.json();
 if(!response.ok)throw Error(response.status===401?'Sign in through the AtlasIQ workspace, then reload the office.':typeof result.error==='string'?result.error:typeof result.detail==='string'?result.detail:'Request could not be completed. Check the investigation state and try again.');
 return result;
}
function RecordedOutput({value}:{value:any}) {
 if(!value)return <p className="muted">No output has been recorded.</p>;
 return <div className="recorded-output">
  {value.executive_finding&&<p className="executive-finding">{content(value.executive_finding)}</p>}
  {value.summary&&<p>{content(value.summary)}</p>}
  {value.human_review_required&&<p className="human-review">Human review required. No external operational action is authorised by this briefing.</p>}
  {value.notice&&<p className="muted">{content(value.notice)}</p>}
  {value.status&&<span className="status-pill">{label(value.status)}</span>}
  {(value.findings||[]).map((finding:any,index:number)=><article key={index}><p>{content(finding.finding||finding.summary||finding)}</p>{finding.source_id&&<code>{finding.source_id}</code>}</article>)}
  {(value.gaps||[]).map((gap:any,index:number)=><p className="gap" key={index}>{typeof gap==='string'?gap:gap.reason||gap.message||gap.defect||'Source evidence is incomplete.'}</p>)}
  {(value.issues?.length||value.audit_issues?.length)?<details><summary>Review issues ({(value.issues?.length||0)+(value.audit_issues?.length||0)})</summary><pre>{JSON.stringify([...(value.issues||[]),...(value.audit_issues||[])],null,2)}</pre></details>:null}
  {(Array.isArray(value.answers)?value.answers:[]).map((answer:any,index:number)=><article key={answer.id||index}><strong>{answer.question||answer.title||'Required answer'}</strong><p>{answer.answer||answer.summary||answer.reason||content(answer)}</p><span className="status-pill">{label(answer.status)}</span>{answer.role&&<small>Responsible specialist: {label(answer.role)}</small>}{(answer.evidence_ids||[]).map((id:string)=><code key={id}>{id} </code>)}</article>)}
  {(Array.isArray(value.sources)?value.sources:Array.isArray(value.evidence)?value.evidence:[]).slice(0,20).map((source:any,index:number)=><article key={source.id||index}><strong>{source.name||source.title||source.id||source.source_id||'Recorded evidence'}</strong><small>{source.source||''} · {source.observed_at||source.retrieved_at||'Time unknown'}</small>{safeURL(source.source_url||source.url)&&<a target="_blank" rel="noopener noreferrer" href={source.source_url||source.url}>Original source ↗</a>}</article>)}
  {(Array.isArray(value.unresolved_gaps)?value.unresolved_gaps:[]).map((gap:any,index:number)=><p className="gap" key={gap.requirement_id||index}>{gap.requirement_id}: {gap.reason}</p>)}
  {value.limitations?.length>0&&<details><summary>Limitations ({new Set(value.limitations).size})</summary>{[...new Set(value.limitations)].map((limitation:any,index:number)=><p className="muted" key={index}>{content(limitation)}</p>)}</details>}
  {value.specialists&&typeof value.specialists==='object'&&Object.entries(value.specialists).map(([role,output]:[string,any])=><details className="specialist-briefing" key={role}><summary>{label(role)} · {label(output.status||'recorded result')}</summary><p>{output.summary}</p>{(output.findings||[]).map((finding:any,index:number)=><article key={index}><p>{content(finding.finding||finding.summary||finding)}</p><small>{finding.source_id||(finding.evidence_ids||[]).join(', ')}</small></article>)}{(output.gaps||[]).map((gap:any,index:number)=><p className="gap" key={index}>{content(gap)}</p>)}<p className="muted">Evidence: {(output.evidence_ids||output.source_ids||[]).join(', ')||'No identifiers returned'}</p></details>)}
  <details><summary>Exact recorded output</summary><pre>{JSON.stringify(value,null,2)}</pre></details>
 </div>;
}

function App() {
 const [systemReduced,setSystemReduced]=useState(()=>window.matchMedia('(prefers-reduced-motion: reduce)').matches);
 const [motionOverride,setMotionOverride]=useState<boolean|null>(null);
 const motionEnabled=officeMotionEnabled(systemReduced,motionOverride);
 useEffect(()=>{const preference=window.matchMedia('(prefers-reduced-motion: reduce)');const update=()=>setSystemReduced(preference.matches);preference.addEventListener('change',update);return()=>preference.removeEventListener('change',update);},[]);
 const [state,setState]=useState<any>(null),[error,setError]=useState('');
 const [selected,setSelected]=useState(''),[selectedRun,setSelectedRun]=useState('');
 const [provenance,setProvenance]=useState<any>(null),[provenanceError,setProvenanceError]=useState('');
 const [activeCaseId,setActiveCaseId]=useState(()=>{const route=workspaceRoute(window.location.hash);if(route.caseId)return route.caseId;try{return sessionStorage.getItem('atlasiq.ui.selected-case')||'';}catch{return '';}}),[detail,setDetail]=useState<any>(null),[taskId,setTaskId]=useState('');
 const [brief,setBrief]=useState(''),[scope,setScope]=useState('global'),[allowPaid,setAllowPaid]=useState(false);
 const [busy,setBusy]=useState(false),[actionMessage,setActionMessage]=useState(''),[caseError,setCaseError]=useState('');
 const [handoffs,setHandoffs]=useState<Record<string,any>>({});
 const seenEvents=useRef<Set<string>|null>(null),handoffTimers=useRef<ReturnType<typeof setTimeout>[]>([]);
 const [refreshVersion,setRefreshVersion]=useState(0);
 const submissionIntent=useRef<any>(null);
 const [assessmentInput,setAssessmentInput]=useState('');
 useEffect(()=>{if(activeCaseId)try{sessionStorage.setItem('atlasiq.ui.selected-case',activeCaseId);}catch{}},[activeCaseId]);
 useEffect(()=>{const sync=()=>{const route=workspaceRoute(window.location.hash);if(route.caseId&&route.caseId!==activeCaseId){setDetail(null);setTaskId('');setCaseError('');setActiveCaseId(route.caseId);}};window.addEventListener('hashchange',sync);window.addEventListener('popstate',sync);return()=>{window.removeEventListener('hashchange',sync);window.removeEventListener('popstate',sync);};},[activeCaseId]);
 useEffect(()=>{
  let closed=false,timer:ReturnType<typeof setTimeout>,snapshot:any=null;
  async function update(){
   try{snapshot=await api('/api/v1/office/state');if(!closed){setState(snapshot);setError('');}}
   catch(failure){if(!closed){setError((failure as Error).message+' Last records retained; movement suspended.');setHandoffs({});}}
   if(!closed)timer=setTimeout(update,snapshotDelay(snapshot,document.hidden));
  }
  update();return()=>{closed=true;clearTimeout(timer);};
 },[refreshVersion]);
 const cases=availableCases(state?.chief?.cases||state?.chief?.investigations);
 useEffect(()=>{
  if(!activeCaseId&&cases.length)setActiveCaseId(caseId(cases[0]));
 },[state?.as_of,activeCaseId]);
 useEffect(()=>{
  if(!activeCaseId){setDetail(null);return;}
  let closed=false,timer:ReturnType<typeof setTimeout>;
  async function update(){
   try{const result=await api('/api/v1/chief/investigations/'+encodeURIComponent(activeCaseId));if(!closed){setDetail(result.investigation||result);setCaseError('');}}
   catch(failure){if(!closed)setCaseError((failure as Error).message+' Displaying the last recorded case.');}
   if(!closed)timer=setTimeout(update,document.hidden?30000:2000);
  }
  update();return()=>{closed=true;clearTimeout(timer);};
 },[activeCaseId,refreshVersion]);
 const chiefEvents=state?.chief?.events||[];
 useEffect(()=>{
  if(!state)return;
  const rows=Array.isArray(chiefEvents)?chiefEvents:[];
  const ids=new Set<string>(rows.map((event:any)=>String(event.id)));
  if(!seenEvents.current){seenEvents.current=ids;return;}
  if(error){ids.forEach(id=>seenEvents.current!.add(id));return;}
  // Freshness uses the same server clock as the persisted event. A local
  // browser clock offset must not suppress a genuine newly observed handoff.
  const recent:Record<string,any>=recentHandoffs(rows,seenEvents.current,state.as_of);
  ids.forEach(id=>seenEvents.current!.add(id));
  while(seenEvents.current.size>2000)seenEvents.current.delete(seenEvents.current.values().next().value!);
  if(Object.keys(recent).length){
   setHandoffs(previous=>({...previous,...recent}));
   const handle=setTimeout(()=>setHandoffs(previous=>{const next={...previous};Object.entries(recent).forEach(([id,event])=>{if(next[id]?.id===event.id)delete next[id];});return next;}),2800);
   handoffTimers.current.push(handle);
  }
 },[state?.as_of,error]);
 useEffect(()=>()=>handoffTimers.current.forEach(clearTimeout),[]);
 const agents=officeAgents(state).map((agent:any)=>{
  const handoff=handoffs[agent.identity];
  return handoff&&!agent.active?{...agent,motionEvent:handoff,activity:handoff.label+' · '+(handoff.message||''),position:{x:agent.deskPosition.x-3,y:agent.deskPosition.y+2}}:agent;
 });
 const chosen=(state?.agents||[]).find((agent:any)=>agent.id===selected);
 const runId=selectedRun||chosen?.run_id;
 useEffect(()=>{
  setProvenance(null);setProvenanceError('');if(!runId)return;
  let cancelled=false;
  api('/api/v1/live-agents/runs/'+encodeURIComponent(runId)+'/provenance').then(value=>{if(!cancelled)setProvenance(value);}).catch(failure=>{if(!cancelled)setProvenanceError(failure.message);});
  return()=>{cancelled=true;};
 },[runId]);
 const caseState=detail?.state||detail?.status;
 const caseScope=detail?.context?.scope||detail?.scope;
 const canRecheck=['waiting_for_evidence','needs_human_input','budget_blocked','paused'].includes(caseState);
 const tasks=Array.isArray(detail?.tasks)?detail.tasks:[];
 const task=tasks.find((item:any)=>item.id===taskId)||(!chosen?.case_id||chosen.case_id===activeCaseId?tasks.find((item:any)=>item.id===chosen?.task_id):null);
 const counts=progressCounts(detail);
 const caseEvents=Array.isArray(detail?.events)?detail.events:[];
 const events=caseEvents.length?caseEvents:(state?.events||[]).filter((event:any)=>!runId||event.run_id===runId);
 function chooseAgent(id:string){const agent=(state?.agents||[]).find((item:any)=>item.id===id);setSelected(id);setSelectedRun('');setTaskId(agent?.task_id||'');if(agent?.case_id&&agent.case_id!==activeCaseId){setActiveCaseId(agent.case_id);setDetail(null);}}
 async function startInvestigation(event:React.FormEvent){
  event.preventDefault();setBusy(true);setActionMessage('');
  try{submissionIntent.current=nextSubmissionIntent(submissionIntent.current,brief,scope,allowPaid);const value=await api('/api/v1/chief/investigations',{brief:brief.trim(),scope,allow_paid:allowPaid,idempotency_key:submissionIntent.current.key});submissionIntent.current=null;const result=value.investigation||value;setActiveCaseId(caseId(result));setDetail(result);setTaskId('');setActionMessage('Investigation submitted. Actual task and review events will appear as the worker records them.');setRefreshVersion(v=>v+1);}
  catch(failure){setActionMessage((failure as Error).message);}finally{setBusy(false);}
 }
 async function control(action:string){
  if(!activeCaseId)return;setBusy(true);setActionMessage('');
  try{const value=await api('/api/v1/chief/investigations/'+encodeURIComponent(activeCaseId)+'/control',{action});setDetail(value.investigation||value);setActionMessage('Request recorded: '+label(action)+'.');setRefreshVersion(v=>v+1);}
  catch(failure){setActionMessage((failure as Error).message);}finally{setBusy(false);}
 }
 async function recheckEvidence(){
  if(!activeCaseId)return;setBusy(true);setActionMessage('');
  try{const value=await api('/api/v1/chief/investigations/'+encodeURIComponent(activeCaseId)+'/input',cachedInputPayload(caseScope,assessmentInput));setDetail(value.investigation||value);setActionMessage('Current cached evidence recorded. Investigation remains paused: review the new inputs, then choose Resume. No model request was replayed.');setRefreshVersion(v=>v+1);}
  catch(failure){setActionMessage((failure as Error).message);}finally{setBusy(false);}
 }
 const runningCount=agents.filter((agent:any)=>agent.state==='working').length;
 return <Workspace {...{state,error,agents,cases,detail,activeCaseId,setActiveCaseId,setDetail,setTaskId,task,chosen,runId,provenance,provenanceError,events,chooseAgent,setSelectedRun,setSelected,selected,brief,setBrief,scope,setScope,allowPaid,setAllowPaid,busy,actionMessage,caseError,startInvestigation,control,recheckEvidence,assessmentInput,setAssessmentInput,motionEnabled,setMotionOverride,systemReduced,motionOverride,api}}
  renderOutput={(value:any)=><RecordedOutput value={value}/>}
  onSaved={(value:any,resume:boolean)=>{setDetail(value);setActionMessage(resume?'Answers saved. '+(value.state==='queued'?'Investigation queued to continue.':'Review the current status and execution allowance.'):'Answers saved. Investigation paused until you choose to resume.');setRefreshVersion(v=>v+1);}}/>;
}
createRoot(document.getElementById('root')!).render(<App/>);
