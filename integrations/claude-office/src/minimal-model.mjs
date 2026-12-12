export const statusLabel=value=>({needs_human_input:'Needs your answer',waiting_for_evidence:'Waiting for sources',budget_blocked:'Usage limit reached',completed:'Ready',completed_with_limitations:'Incomplete',under_review:'Checking findings',running:'Investigating',queued:'Queued',paused:'Paused',failed:'Failed',cancelled:'Cancelled',assigned:'Queued',revision_requested:'Checking findings'})[value]||String(value||'No investigation selected').replaceAll('_',' ');
export function humanInput(detail){
 const input=detail?.human_input;
 return {revision:input?.revision??0,questions:Array.isArray(input?.questions)?input.questions:[],system_gaps:Array.isArray(input?.system_gaps)?input.system_gaps:[],resume_blocker:input?.resume_blocker||null};
}
export function answerDraft(questions){return Object.fromEntries(questions.map(q=>[q.id,{answer:typeof q.answer==='string'?q.answer:'',unknown:q.unknown===true}]));}
export function unansweredQuestions(questions,draft){return questions.filter(q=>{const value=draft?draft[q.id]:q;return !value?.unknown&&!String(value?.answer||'').trim();});}
export function draftResumeBlocked(input,draft){return Boolean(input.resume_blocker)&&!(/questions still need an answer/i.test(input.resume_blocker)&&unansweredQuestions(input.questions,draft).length===0);}
export function canFollowup(input){return input.questions.length>0&&unansweredQuestions(input.questions).length===0&&Boolean(input.resume_blocker)&&/allowance|limit|another model pair/i.test(input.resume_blocker);}
export function answerPayload(input,draft,resume,submissionId){
 const answers=input.questions.map(q=>({question_id:q.id,answer:draft[q.id]?.unknown?'':String(draft[q.id]?.answer||'').trim(),unknown:draft[q.id]?.unknown===true})).filter(a=>a.unknown||a.answer);
 return {answers,expected_revision:input.revision,submission_id:submissionId,resume};
}
export function answerIntent(previous,payload,createId=()=>crypto.randomUUID()){
 const fingerprint=JSON.stringify({...payload,submission_id:undefined});
 return previous?.fingerprint===fingerprint?previous:{fingerprint,id:createId()};
}
export function shortText(value,fallback='Details are available in Activity.'){
 if(typeof value==='string')return value;
 if(value&&typeof value==='object')return value.message||value.summary||value.defect||value.reason||value.question||fallback;
 return fallback;
}
export function caseDirection(detail){
 const input=humanInput(detail),state=detail?.state||detail?.status;
 if(state==='needs_human_input'&&input.questions.length)return 'Answer the missing questions to continue.';
 if(state==='needs_human_input'||state==='waiting_for_evidence')return 'The available evidence could not answer every question. Review the gaps below.';
 if(state==='budget_blocked')return 'The existing execution allowance was reached. Review the limit before continuing.';
 if(state==='paused')return 'Your investigation is paused. Resume when you are ready.';
 if(state==='completed')return 'Findings are ready for your review.';
 if(state==='completed_with_limitations')return 'Findings are available, with unresolved limitations.';
 if(state==='failed')return 'This investigation stopped after an error. Open Activity for the recorded cause.';
 if(state==='cancelled')return 'This investigation was cancelled. Its recorded results are preserved.';
 return 'AtlasIQ is checking the available evidence. You can leave this page while it works.';
}

export function caseTitle(value){
 const text=typeof value==='string'?value:'Untitled investigation';
 return text.startsWith('Automatic post-run review of recorded live-feed investigation ')?'Review of a recorded investigation':text;
}

export function workspaceRoute(hash){
 const [route,query='']=String(hash||'').replace(/^#/,'').split('?');
 return {view:['overview','investigations','office'].includes(route)?route:'overview',caseId:new URLSearchParams(query).get('case')||''};
}
