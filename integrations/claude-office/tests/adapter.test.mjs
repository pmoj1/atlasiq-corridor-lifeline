import {test} from 'node:test';
import assert from 'node:assert/strict';
import {officeAgents,snapshotDelay,safeURL,availableCases,caseId,progressCounts,motionAllowed,selectedEvents,nextSubmissionIntent,cachedInputPayload,recentHandoffs,officeMotionEnabled} from '../src/adapter.mjs';

test('supported roles derive activity exclusively from current backend state',()=>{
 const result=officeAgents({agents:[{id:'chief-of-staff',name:'Chief of Staff',status:'under_review',supported:true,kind:'deterministic'},{id:'sentinel',name:'Sentinel',status:'working',supported:true,kind:'model'},{id:'auditor',name:'Auditor',status:'capped',supported:true,kind:'model'},{id:'vanguard',status:'unavailable',kind:'unavailable',supported:false}]});
 assert.equal(result.length,3);assert.equal(result[0].role,'boss');assert.equal(result[0].state,'working');assert.equal(result[1].state,'working');assert.equal(result[2].state,'idle');assert.equal(result[2].role,'code-reviewer');
});
test('idle failed capped unknown roles do not animate work',()=>{
 for(const status of ['idle','failed','capped','unavailable','paused','cancelled',null])assert.equal(officeAgents({agents:[{id:'a',status,supported:true}]})[0].state,'idle');
});
test('deterministic work remains visible despite exhausted paid budget',()=>{
 const roles=officeAgents({model_state:{used_today:8,max_runs_per_day:8},agents:[{id:'quant',name:'Quant',status:'running',execution_kind:'deterministic',supported:true}]});
 assert.equal(roles[0].state,'working');assert.equal(roles[0].execution_kind,'deterministic');
});
test('ten role desks are distinct and chief oversees specialist floor',()=>{
 const ids=['chief-of-staff','atlas-prime','sentinel','vanguard','navigator','supply','quant','oracle','resolve','auditor'];
 const roles=officeAgents({agents:ids.map(id=>({id,name:id,status:'idle',supported:true}))});
 assert.equal(new Set(roles.map(role=>JSON.stringify(role.position))).size,10);
 assert(roles[0].position.y<roles.find(role=>role.id==='sentinel').position.y);
});
test('actual task transitions produce distinct motion targets without random movement',()=>{
 const idle=officeAgents({agents:[{id:'sentinel',status:'idle',supported:true}]})[0];
 const running=officeAgents({agents:[{id:'sentinel',status:'working',supported:true}]})[0];
 assert.notDeepEqual(idle.position,running.position);assert.deepEqual(idle.position,officeAgents({agents:[{id:'sentinel',status:'idle',supported:true}]})[0].position);
 assert(motionAllowed(idle,running));assert(!motionAllowed(idle,idle));assert(!motionAllowed(running,{status:'cancelled'}));
 assert(!motionAllowed(idle,running,true));assert(!motionAllowed(idle,running,false,true));
});
test('recorded handoff is presentation motion and does not set actual working state',()=>{
 const idle=officeAgents({agents:[{id:'sentinel',status:'idle',supported:true}]})[0];
 const presented={...idle,motionEvent:{id:42,event:'task_completed'}};
 assert.equal(presented.state,'idle');assert(motionAllowed(idle,presented));assert(!motionAllowed(idle,presented,true));
});
test('polling reflects visibility and real work',()=>{
 assert.equal(snapshotDelay({agents:[{status:'working'}]},false),1000);assert.equal(snapshotDelay({agents:[{status:'idle'}]},false),4000);assert.equal(snapshotDelay({agents:[{status:'working'}]},true),30000);
});
test('web evidence links reject executable protocols and credentials',()=>{
 assert(safeURL('https://www.gdacs.org'));for(const value of ['javascript:alert(1)','file:///private/key','https://user:secret@example.test/report','http://user@example.test/report'])assert(!safeURL(value));
});
test('case lists and coverage count recorded outcomes without invented percentages',()=>{
 assert.equal(availableCases({items:[{id:'case'}]}).length,1);assert.equal(availableCases({cases:[{}]}).length,1);assert.equal(availableCases(null).length,0);assert.equal(caseId({investigation_id:'actual'}),'actual');
 assert.deepEqual(progressCounts({requirements:[{status:'answered'},{status:'pending'},{status:'blocked'},{status:'partially_answered'}]}),{total:4,answered:1,blocked:1});
});
test('selected historical events are isolated from current office roster',()=>{
 const events=[{id:1,case_id:'old'},{id:2,investigation_id:'current'}];
 assert.deepEqual(selectedEvents(events,'old'),[events[0]]);assert.equal(officeAgents({chief:{events},agents:[{id:'sentinel',status:'idle'}]})[0].state,'idle');
});


test('cancelled or blocked task state stops motion even when last role label was idle',()=>{
 assert(!motionAllowed({active:true},{status:'idle',stage:'cancelled'}));
 assert(!motionAllowed({motionEvent:{id:1}},{status:'idle',stage:'paused'}));
});

test('native walking frames exist for every implemented default sprite and movement direction',async()=>{
 const {access}=await import('node:fs/promises');
 const {walkFrame}=await import('../vendor/src/walk.ts');
 for(const sprite of ['Me-1','Claude-1','employee-1','employee-2','employee-3']){
  for(const direction of ['front-left','front-right','rear-left']){
   const path=`/office/sprites/characters/${sprite}-${direction}.png`;
   assert.equal(walkFrame(path,false,140),path);
   for(let frame=1;frame<=4;frame++){
    const selected=walkFrame(path,true,(frame-1)*140);
    assert(selected.endsWith(`-walk${frame}.webp`));
    await access(new URL('../public/'+selected.replace('/office/',''),import.meta.url));
   }
  }
 }
});


test('failed retries retain the submission intent, changed briefs get a new key',()=>{
 let generated=0;const id=()=>`key-${++generated}`;
 const first=nextSubmissionIntent(null,'  Investigate Perth  ','global',false,id);
 assert.equal(nextSubmissionIntent(first,'Investigate Perth','global',false,id).key,first.key);
 assert.notEqual(nextSubmissionIntent(first,'Investigate Pilbara','global',false,id).key,first.key);
 assert.notEqual(nextSubmissionIntent(null,'Investigate Perth','global',false,id).key,first.key);
});

test('cached evidence recheck adds an assessment only to mining scope',()=>{
 assert.deepEqual(cachedInputPayload('global','assessment'),{refresh_cached_evidence:true});
 assert.deepEqual(cachedInputPayload('mine','  saved-id  '),{refresh_cached_evidence:true,assessment_id:'saved-id'});
 assert.deepEqual(cachedInputPayload('mine',' '),{refresh_cached_evidence:true});
});


test('new handoffs use server snapshot time and preserve actual owner without replaying history',()=>{
 const rows=[{id:10,event:'task_completed',actor:'quant',at:'2026-12-12T00:00:00Z'},{id:11,event:'revision_requested',actor:'chief-of-staff',role:'navigator',at:'2026-12-12T00:00:02Z'},{id:9,event:'task_completed',actor:'supply',at:'2026-12-11T23:50:00Z'}];
 const result=recentHandoffs(rows,new Set(['10']),'2026-12-12T00:00:05Z');
 assert.deepEqual(Object.keys(result),['navigator']);assert.equal(result.navigator.id,11);assert.equal(result.navigator.actor,'chief-of-staff');
 assert.deepEqual(recentHandoffs(rows,new Set(['10','11']),'2026-12-12T00:00:05Z'),{});
 assert.deepEqual(recentHandoffs(rows,new Set(),'invalid'),{});
});


test('office motion honors the system by default and explicit page override only',()=>{
 assert.equal(officeMotionEnabled(true,null),false);assert.equal(officeMotionEnabled(false,null),true);
 assert.equal(officeMotionEnabled(true,true),true);assert.equal(officeMotionEnabled(false,false),false);
});
