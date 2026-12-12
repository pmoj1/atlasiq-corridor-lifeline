import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import FurnitureRenderer from '../vendor/src/components/FurnitureRenderer';
import {ROOMS} from '../vendor/src/rooms';
import OfficeCharacter from './OfficeCharacter';
import {officeAgents, snapshotDelay, safeURL, availableCases, caseId, progressCounts, roleId, nextSubmissionIntent, cachedInputPayload, recentHandoffs, officeMotionEnabled} from './adapter.mjs';
import '../vendor/src/styles/office.css';
import './office.css';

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
  {(value.gaps||[]).map((gap:any,index:number)=><p className="gap" key={index}>{content(gap)}</p>)}
  {[...(Array.isArray(value.issues)?value.issues:[]),...(Array.isArray(value.audit_issues)?value.audit_issues:[])].map((issue:any,index:number)=><article className="review-issue" key={issue.id||index}><strong>{issue.title||issue.defect||issue.reason||'Recorded review issue'}</strong><p>{issue.message||issue.question||issue.description||content(issue)}</p><small>Assigned to {label(issue.role||issue.owner||issue.assigned_role)}{issue.task_id?' · '+issue.task_id:''}</small>{(issue.acceptance_criteria||issue.expected_output)&&<p>Required correction: {content(issue.acceptance_criteria||issue.expected_output)}</p>}</article>)}
  {(Array.isArray(value.answers)?value.answers:[]).map((answer:any,index:number)=><article key={answer.id||index}><strong>{answer.question||answer.title||'Required answer'}</strong><p>{answer.answer||answer.summary||answer.reason||content(answer)}</p><span className="status-pill">{label(answer.status)}</span>{answer.role&&<small>Responsible specialist: {label(answer.role)}</small>}{(answer.evidence_ids||[]).map((id:string)=><code key={id}>{id} </code>)}</article>)}
  {(Array.isArray(value.sources)?value.sources:Array.isArray(value.evidence)?value.evidence:[]).slice(0,20).map((source:any,index:number)=><article key={source.id||index}><strong>{source.name||source.title||source.id||source.source_id||'Recorded evidence'}</strong><small>{source.source||''} · {source.observed_at||source.retrieved_at||'Time unknown'}</small>{safeURL(source.source_url||source.url)&&<a target="_blank" rel="noopener noreferrer" href={source.source_url||source.url}>Original source ↗</a>}</article>)}
  {(Array.isArray(value.unresolved_gaps)?value.unresolved_gaps:[]).map((gap:any,index:number)=><p className="gap" key={gap.requirement_id||index}>{gap.requirement_id}: {gap.reason}</p>)}
  {(Array.isArray(value.limitations)?[...new Set(value.limitations)]:[]).map((limitation:any,index:number)=><p className="muted" key={index}>{content(limitation)}</p>)}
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
 const [activeCaseId,setActiveCaseId]=useState(''),[detail,setDetail]=useState<any>(null),[taskId,setTaskId]=useState('');
 const [brief,setBrief]=useState(''),[scope,setScope]=useState('global'),[allowPaid,setAllowPaid]=useState(false);
 const [busy,setBusy]=useState(false),[actionMessage,setActionMessage]=useState(''),[caseError,setCaseError]=useState('');
 const [handoffs,setHandoffs]=useState<Record<string,any>>({});
 const seenEvents=useRef<Set<string>|null>(null),handoffTimers=useRef<ReturnType<typeof setTimeout>[]>([]);
 const [refreshVersion,setRefreshVersion]=useState(0);
 const submissionIntent=useRef<any>(null);
 const [assessmentInput,setAssessmentInput]=useState('');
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
 const task=tasks.find((item:any)=>item.id===taskId)||tasks.find((item:any)=>roleId(item.role)===roleId(chosen?.id));
 const counts=progressCounts(detail);
 const caseEvents=Array.isArray(detail?.events)?detail.events:[];
 const events=caseEvents.length?caseEvents:(state?.events||[]).filter((event:any)=>!runId||event.run_id===runId);
 function chooseAgent(id:string){setSelected(id);setSelectedRun('');setTaskId('');}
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
 return <div className={'atlas-office '+(motionEnabled?'motion-enabled':'motion-paused')}>
  <header><a href="/office/" className="logo"><img src="/assets/mining-brand.svg" alt="AtlasIQ"/></a><span>Agent command centre</span>
   <nav aria-label="AtlasIQ workspaces"><a href="/#command?scope=global">Global map</a><a href="/#intelligence?scope=global">Intelligence</a><a href="/#agents?scope=global">Agent details</a><a href="/#workflows?scope=global">Workflows</a></nav><time>{state?when(state.as_of):'Connecting'}</time>
  </header>
  <div className={'office-status'+(error?' disconnected':'')} role="status"><strong>{error?'Telemetry unavailable / last records':state?'Connected to recorded execution':'Connecting'}</strong><span>{state?.connection?.configured?'OpenAI configured':'OpenAI not configured'}</span><span>{state?.model_state?.used_today??'Unknown'} / {state?.model_state?.max_runs_per_day??'Unknown'} daily paid attempts · resets 08:00 AWST</span><span>{error?'Current activity unconfirmed':runningCount+' roles working'}</span></div>
  {error&&<p className="error">{error} <a href="/">Open workspace</a></p>}
  <main>
   <section className="scene-panel">
    <div className="scene-heading"><div><h1>AtlasIQ operations floor</h1><p>Chief of Staff supervision · Assigned specialists · Recorded task handoffs</p></div><span>{error?'Activity unconfirmed':runningCount+' roles working now'}</span><a className="scene-action" href="#chief-control">New investigation</a></div>
    <div className="scene-scroll"><div className={'room-container'+(error?' telemetry-halted':'')}>
     <img className="atlas-room-art" src="/office/rooms/office-day.png" alt="Isometric AtlasIQ intelligence office"/>
     <div className="atlas-wall-sign" aria-label="AtlasIQ intelligence operations wall branding"><img src="/assets/mining-brand.svg" alt="AtlasIQ"/><span>Intelligence operations</span></div>
     <div className="office-wall-board"><strong>Operational watch</strong><span>{error?'Telemetry unavailable':runningCount+' active roles'}</span><small>{cases.length} recorded investigations</small></div>
     <div className="chief-office-sign">Chief of Staff<small>Review & assignment</small></div>
     <FurnitureRenderer items={furniture}/>
     {agents.map((agent:any)=><OfficeCharacter key={agent.id} agent={agent} selected={selected===agent.id} halted={Boolean(error)} motionEnabled={motionEnabled} onSelect={chooseAgent}/>)}
    </div></div>
    <div className="office-legend"><span><i className="live-dot"/>Actual work</span><span>Walking represents a recorded task handoff</span><span>Collector services run independently</span></div>
    <div className="motion-preference"><p>{systemReduced&&motionOverride!==true?'Reduced motion is enabled on this device. Enable office motion to animate recorded work.':motionEnabled?'Office motion follows recorded work and handoffs. Idle characters do not wander.':'Office motion is paused on this page. Recorded work remains visible.'}</p><button type="button" aria-pressed={motionEnabled} onClick={()=>setMotionOverride(!motionEnabled)}>{motionEnabled?'Pause office motion':'Enable office motion'}</button></div>
    <section id="chief-control" className="chief-control" aria-label="Chief of Staff control panel">
     <div className="section-title"><div><h2>Chief of Staff</h2><p>Define the question. Assign the specialists. Review every requirement.</p></div><span className="status-pill">Supervisor {label(state?.chief?.worker?.state||state?.chief?.worker?.status||'state unknown')}</span></div>
     {state?.chief?.automatic_review&&<p className="automatic-review" title={state.chief.automatic_review.notice}>Automatic post-run review: <strong>{label(state.chief.automatic_review.status||state.chief.automatic_review.state)}</strong>{typeof state.chief.automatic_review.reviewed_count==='number'?' · '+state.chief.automatic_review.reviewed_count+' recorded runs reviewed':''}{typeof state.chief.automatic_review.backlog_count==='number'?' · '+state.chief.automatic_review.backlog_count+' awaiting review':''}<small>{state.chief.automatic_review.makes_model_requests===false?'Reviews existing completed/failed model-run records; no new model requests.':'Review monitor availability is reported separately from task execution.'}</small></p>}
     <form onSubmit={startInvestigation} className="brief-form"><label htmlFor="chief-brief">Investigation brief<textarea id="chief-brief" value={brief} onChange={event=>setBrief(event.target.value)} placeholder="What do you need to understand? Include the location, time horizon and decision." rows={3} minLength={10} maxLength={2000} required/></label><div className="brief-options"><label htmlFor="chief-scope">Operational context<select id="chief-scope" value={scope} onChange={event=>setScope(event.target.value)}><option value="global">Global intelligence / real cached sources</option><option value="mine">Mining demonstration / synthetic operating inputs</option></select></label><label className="paid-option"><input type="checkbox" checked={allowPaid} onChange={event=>setAllowPaid(event.target.checked)}/>Allow bounded OpenAI analysis within the existing daily cap</label><button type="submit" disabled={busy||Boolean(error)} className="primary">{busy?'Submitting…':'Start investigation'}</button></div><p className="muted">Evidence checks and calculations use existing cached sources and tools. No external operational action is authorised.</p></form>
     {actionMessage&&<p className="action-message" role="status">{actionMessage}</p>}
     <div className="case-toolbar"><label htmlFor="chief-case">Investigation<select id="chief-case" value={activeCaseId} onChange={event=>{setActiveCaseId(event.target.value);setDetail(null);setTaskId('');}}><option value="">Select a recorded investigation</option>{cases.map((item:any)=><option key={caseId(item)} value={caseId(item)}>{label(item.state||item.status)} · {String(item.brief||caseId(item)).slice(0,85)}</option>)}</select></label><div className="case-actions"><button onClick={()=>control(caseState==='paused'?'resume':'run')} disabled={busy||!detail||terminal.has(caseState)||['waiting_for_evidence','needs_human_input','budget_blocked'].includes(caseState)||Boolean(error)||Boolean(caseError)}>{caseState==='paused'?'Resume':'Run'}</button><button onClick={()=>control('pause')} disabled={busy||!detail||terminal.has(caseState)||caseState==='paused'||Boolean(error)||Boolean(caseError)}>Pause</button><button onClick={()=>control('cancel')} disabled={busy||!detail||terminal.has(caseState)||Boolean(error)||Boolean(caseError)}>Cancel</button></div></div>
     {detail&&<p className="control-notice">Pause stops new tasks. A model request already issued may still finish. Cancel stops subsequent operations where possible.</p>}
     {canRecheck&&<div className="evidence-recheck"><div><h3>Resolve missing information</h3><p>Recheck the latest evidence already held by AtlasIQ. This records new case inputs and pauses the investigation until you choose Resume.</p>{caseScope==='mine'&&<label htmlFor="chief-assessment-input">Saved synthetic assessment ID (optional)<input id="chief-assessment-input" value={assessmentInput} onChange={event=>setAssessmentInput(event.target.value)} maxLength={128} placeholder="Use an existing saved mining assessment"/></label>}</div><button type="button" onClick={recheckEvidence} disabled={busy||Boolean(error)||Boolean(caseError)}>Recheck current cached evidence</button></div>}
     {caseError&&<p className="error">{caseError}</p>}
     {!detail&&<p className="empty-state">Start an investigation or choose its recorded history to inspect assignments, evidence gaps and review decisions.</p>}
     {detail&&<><div className="case-summary"><span className={'status-pill state-'+caseState}>{label(caseState)}</span><p>{detail.brief}</p><div className="case-counters"><span><strong>{counts.answered}/{counts.total}</strong> requirements answered</span><span><strong>{counts.blocked}</strong> blocked</span><span><strong>{detail.cycle??0}</strong> review cycles</span><span><strong>{detail.metrics?.model_requests??detail.metrics?.model_calls??'Unknown'}</strong> model requests</span></div></div>
      <div className="chief-hierarchy"><span>Founder / human reviewer</span><b>↓</b><strong>Chief of Staff · quality & completeness</strong><b>↓</b><span>Atlas Prime · scheduling & dependencies</span><b>↓</b><span>Assigned specialist executors</span></div>
      <h3>Question coverage</h3>{detail.brief_coverage?.notice&&<p className="coverage-notice">{detail.brief_coverage.notice}</p>}<div className="coverage-table"><table><thead><tr><th>Required answer</th><th>Owner</th><th>Coverage</th></tr></thead><tbody>{(detail.requirements||[]).map((item:any)=><tr key={item.id}><td>{item.question}<small>{item.reason||'Awaiting recorded assessment.'}</small></td><td>{label(item.role)}</td><td><span className={'status-pill state-'+item.status}>{label(item.status)}</span></td></tr>)}</tbody></table></div>
      <h3>Assignments & revision work</h3><div className="task-list">{tasks.map((item:any)=><button key={item.id} className={taskId===item.id?'selected':''} onClick={()=>{setTaskId(item.id);setSelected(item.role);}}><span><strong>{label(item.role)}</strong><em>{label(item.state||item.status)}</em></span><p>{item.objective}</p><small>{item.output?.execution_kind||item.execution_kind||'Executor classification in recorded output'} · attempt {item.attempt??0} · revision {item.revision??0}{item.parent_review_id?' · returned by review':''}</small></button>)}</div>
      <h3>Chief review decisions</h3>{!(detail.reviews||[]).length&&<p className="muted">No review decision has been recorded.</p>}{(detail.reviews||[]).map((review:any,index:number)=><details className="review-record" key={review.id||index}><summary>{label(review.status)} · cycle {review.cycle??index+1}</summary><RecordedOutput value={review}/></details>)}
      {detail.briefing&&<section className="final-briefing"><h3>Recorded briefing</h3><RecordedOutput value={detail.briefing}/></section>}
      <details className="limits"><summary>Execution limits & stopping conditions</summary><pre>{JSON.stringify({limits:detail.limits,metrics:detail.metrics,allow_paid:detail.allow_paid},null,2)}</pre><p>Missing evidence, repeated failure, cancellation or a reached limit stops further work. No unbounded paid loop is implied.</p></details>
     </>}
    </section>
    <section className="roster-section"><div className="section-title"><h2>Agent organisation</h2><span>Current backend state</span></div><div className="roster">{(state?.agents||[]).filter((agent:any)=>agent.supported).map((agent:any)=><button key={agent.id} onClick={()=>chooseAgent(agent.id)} className={selected===agent.id?'selected':''}><strong>{agent.name}</strong><span className={'state-'+agent.status}>{error?'Last: ':''}{label(agent.status)}</span><small>{agent.execution_kind||agent.kind} · {agent.activity||agent.detail}</small></button>)}</div></section>
    <div className="collector-grid" aria-label="Source monitoring services">{(state?.collectors||[]).map((collector:any)=><a key={collector.id} href="/#agents?scope=global"><strong>{collector.name||collector.id}</strong><span>{error?'Last: ':''}{collector.status||'Unknown'}{collector.checking?' · fetching':collector.enabled?' · monitoring enabled':' · paused'}</span><small>Deterministic source service · {collector.record_count??'Unknown'} cached records</small></a>)}</div>
    <section className="run-history"><h2>Recorded OpenAI investigations</h2><p>Historical receipts remain separate from current specialist activity.</p><div>{(state?.runs||[]).map((run:any)=><button key={run.id} className={runId===run.id?'selected':''} onClick={()=>{setSelectedRun(run.id);setSelected('');setTaskId('');}}><strong>{run.status}</strong><code>{run.id?.slice(0,12)}</code><small>{when(run.started_at)} · {run.provider_receipt_count??'Unknown'} model receipts</small></button>)}</div></section>
    <details className="future-roles"><summary>Executor availability</summary>{(state?.agents||[]).map((agent:any)=><p key={agent.id}>{agent.name}: {agent.supported?agent.execution_kind||agent.kind:'unavailable'} · {agent.detail}</p>)}</details>
   </section>
   <aside aria-label="Execution inspector">
    <div className="inspector-title"><h2>{task?label(task.role):chosen?.name||(runId?'Recorded model investigation':'Execution inspector')}</h2><span className="status-pill">{task?label(task.state):chosen?label(chosen.status):'Select a record'}</span></div>
    <p>{task?.objective||chosen?.activity||chosen?.detail||'Select a character, assignment or investigation to inspect its real records.'}</p>
    {chosen&&<p className="muted">{chosen.execution_kind||chosen.kind} · {chosen.task_id||chosen.run_id||'No current task assigned'}</p>}
    {task&&<><h3>Task acceptance criteria</h3><p>{content(task.acceptance_criteria||'No criteria returned.')}</p><p className="muted">Started {when(task.started_at)}<br/>Finished {when(task.finished_at)}<br/>Dependencies: {(task.depends_on||[]).join(', ')||'None'}</p>{task.error&&<p className="gap">{content(task.error)}</p>}<h3>Recorded tool result</h3><RecordedOutput value={task.output}/></>}
    {runId&&<p className="selected-run">{runId}</p>}{provenanceError&&<p className="error">{provenanceError}</p>}
    {provenance&&<><h3>Evidence and model receipts</h3><p>{provenance.run?.status} · Recorded {when(provenance.run?.finished_at)}</p><details><summary>Actual model request IDs and usage ({provenance.run?.model_calls?.length??0})</summary><pre>{JSON.stringify(provenance.run?.model_calls||[],null,2)}</pre></details>{(provenance.sources||[]).slice(0,16).map((source:any)=><details key={source.id}><summary>{source.name||source.title||source.id}</summary><p>{source.source} · {source.status||source.health||'Unknown health'}</p><p>Observed {source.observed_at||'Unknown'} · Retrieved {source.retrieved_at||'Unknown'}</p>{safeURL(source.source_url||source.url)&&<a target="_blank" rel="noopener noreferrer" href={source.source_url||source.url}>Original source ↗</a>}</details>)}</>}
    <h3>Recorded execution timeline</h3><div className="events">{events.slice(-40).reverse().map((event:any,index:number)=><article key={event.id||index}><strong>{label(event.actor||'Coordinator')} / {label(event.tool||event.event||event.stage)}</strong><small>{when(event.at)} · {label(event.status||event.state)} · #{event.id}</small>{event.message&&<p>{event.message}</p>}</article>)}{!events.length&&<p>No execution events have been returned for this selection.</p>}</div>
   </aside>
  </main>
  <footer>Native Claude-Office components and original art by W17ANT · AtlasIQ operational intelligence · <a href="/office/LICENSE">MIT licence</a> · <a href="/office/NOTICE.md">Asset notice</a> · <a href="/office/THIRD-PARTY-LICENSES.txt">Dependency licences</a></footer>
 </div>;
}
createRoot(document.getElementById('root')!).render(<App/>);
