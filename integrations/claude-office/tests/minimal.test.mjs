import {test} from 'node:test';
import assert from 'node:assert/strict';
import {humanInput,answerDraft,answerPayload,answerIntent,statusLabel,caseDirection,shortText,unansweredQuestions,draftResumeBlocked,canFollowup} from '../src/minimal-model.mjs';

test('answers use only projected questions and preserve source gaps separately',()=>{
 const input=humanInput({human_input:{revision:3,questions:[{id:'route',question:'Which route?',answer:'Road A',unknown:false}],system_gaps:[{id:'source',reason:'Evidence identifiers were not returned.'}]}});
 const draft={...answerDraft(input.questions),source:{answer:'invented citation'},otherCase:{answer:'other shipment'}};
 assert.deepEqual(answerPayload(input,draft,false,'intent-123'),{answers:[{question_id:'route',answer:'Road A',unknown:false}],expected_revision:3,submission_id:'intent-123',resume:false});
 assert.equal(input.system_gaps[0].id,'source');
});

test('unknown means unknown, not a stale value or empty assertion',()=>{
 const input={revision:1,questions:[{id:'axle'},{id:'terminal'},{id:'cargo'}]};
 const payload=answerPayload(input,{axle:{answer:'20 tonnes',unknown:true},terminal:{answer:'   '},cargo:{answer:'  gold  ',unknown:false}},true,'intent-456');
 assert.deepEqual(payload.answers,[{question_id:'axle',answer:'',unknown:true},{question_id:'cargo',answer:'gold',unknown:false}]);
 assert.equal(payload.resume,true);
});

test('uncertain save retry retains intent while edited facts, revision or resume require a new intent',()=>{
 const payload={answers:[{question_id:'route',answer:'Road A',unknown:false}],expected_revision:1,resume:false};
 let id=0;const create=()=>String(++id);const first=answerIntent(null,payload,create);
 assert.equal(answerIntent(first,{...payload,submission_id:'ignored'},create),first);
 assert.notEqual(answerIntent(first,{...payload,resume:true},create).id,first.id);
 assert.notEqual(answerIntent(first,{...payload,expected_revision:2},create).id,first.id);
 assert.notEqual(answerIntent(first,{...payload,answers:[{question_id:'route',answer:'Road B',unknown:false}]},create).id,first.id);
});

test('human-input UI never invents answer fields from an evidence failure',()=>{
 const detail={state:'needs_human_input',human_input:{revision:0,questions:[],system_gaps:[{reason:'No source IDs returned'}]}};
 assert.equal(humanInput(detail).questions.length,0);
 assert.match(caseDirection(detail),/available evidence/);
 assert.match(caseDirection({...detail,human_input:{questions:[{id:'route'}]}}),/Answer the missing questions/);
 assert.notEqual(statusLabel('completed_with_limitations'),statusLabel('completed'));
});

test('human copy does not stringify diagnostic objects into the main answer',()=>{
 assert.equal(shortText({defect:'No dated road notice'}),'No dated road notice');
 assert.equal(shortText({internal_id:'abc'}),'Details are available in Activity.');
 assert.equal(humanInput(null).resume_blocker,null);
});

test('completing a partial draft can resume without mistaking missing answers for exhausted execution',()=>{
 const input={questions:[{id:'route',answer:'Road A'},{id:'axle',answer:''}],resume_blocker:'Some questions still need an answer or an explicit unknown.'};
 assert.equal(unansweredQuestions(input.questions).length,1);
 assert(draftResumeBlocked(input,{route:{answer:'Road A'},axle:{answer:''}}));
 assert(!draftResumeBlocked(input,{route:{answer:'Road A'},axle:{unknown:true}}));
 assert(!canFollowup(input));
 const saved={questions:[{id:'route',answer:'Road A'},{id:'axle',unknown:true}],resume_blocker:'The previous model analysis cannot be reused. This case cannot start another model pair.'};
 assert(canFollowup(saved));
 assert(draftResumeBlocked(saved,answerDraft(saved.questions)));
 assert(!canFollowup({...saved,questions:input.questions}));
});

test('workspace deep links retain case identity and choose only supported view names',async()=>{
 const {workspaceRoute}=await import('../src/minimal-model.mjs');
 assert.deepEqual(workspaceRoute('#investigations?case=case-one'),{view:'investigations',caseId:'case-one'});
 assert.deepEqual(workspaceRoute('#office?case=case%20two'),{view:'office',caseId:'case two'});
 assert.deepEqual(workspaceRoute('#overview'),{view:'overview',caseId:''});
 assert.deepEqual(workspaceRoute('#unknown?case=original'),{view:'overview',caseId:'original'});
});
