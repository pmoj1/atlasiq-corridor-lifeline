"""Independent offline Chief failure probes; all executors are injected fixtures."""
import sys
from pathlib import Path
import json,tempfile,threading,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from corridor_lifeline.chief_of_staff import ChiefOfStaff

class ChiefIndependent(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.engines=[]
 def tearDown(self):
  for e in self.engines:e.close()
  self.tmp.cleanup()
 def engine(self,fn):
  e=ChiefOfStaff(Path(self.tmp.name)/'ledger.db',executor=fn,lease_seconds=1);self.engines.append(e);return e
 def answer(self,role,task,ctx):
  return {'status':'completed','summary':'Offline fixture output for '+role,'evidence_ids':['fixture:source'],'issues':[],
   'requirement_results':[{'id':r['id'],'status':'answered','reason':'Explicit offline fixture coverage'} for r in ctx['requirements'] if r['role']==role]}
 def drain(self,e,identity,steps=30):
  for _ in range(steps):
   e.step(identity);c=e.get(identity)
   if c['state'] not in ('queued','running','revision_requested','under_review'):return c
  return e.get(identity)
 def mutate(self,e,identity,fn):
  with e._db(True) as db:
   c=e._load(db,identity);fn(c);e._save(db,c)
 def test_cancel_discards_late_output_without_reopening(self):
  entered=threading.Event();release=threading.Event()
  def execute(role,task,ctx):entered.set();release.wait(2);return self.answer(role,task,ctx)
  e=self.engine(execute);c=e.create('Offline cancellation fixture',roles=['sentinel']);t=threading.Thread(target=e.step,args=(c['id'],));t.start();self.assertTrue(entered.wait(1))
  e.control(c['id'],'cancel');release.set();t.join(2);self.assertFalse(t.is_alive())
  final=e.get(c['id']);self.assertEqual(final['state'],'cancelled');self.assertEqual(final['tasks'][0]['state'],'cancelled');self.assertIsNone(final['tasks'][0]['output'])
 def test_pause_retains_late_result_but_does_not_advance(self):
  entered=threading.Event();release=threading.Event()
  def execute(role,task,ctx):entered.set();release.wait(2);return self.answer(role,task,ctx)
  e=self.engine(execute);c=e.create('Offline pause fixture',roles=['sentinel']);t=threading.Thread(target=e.step,args=(c['id'],));t.start();self.assertTrue(entered.wait(1))
  e.control(c['id'],'pause');release.set();t.join(2);final=e.get(c['id']);self.assertEqual(final['state'],'paused')
  before=final['metrics']['task_attempts'];e.step(c['id']);self.assertEqual(e.get(c['id'])['metrics']['task_attempts'],before)
 def test_two_instances_do_not_execute_same_task(self):
  entered=threading.Event();release=threading.Event();calls=[]
  def execute(role,task,ctx):calls.append(task['id']);entered.set();release.wait(2);return self.answer(role,task,ctx)
  e=self.engine(execute);second=self.engine(execute);c=e.create('Offline competing owner fixture',roles=['sentinel']);t=threading.Thread(target=e.step,args=(c['id'],));t.start();self.assertTrue(entered.wait(1))
  second.step(c['id']);self.assertEqual(len(calls),1);release.set();t.join(2);self.assertFalse(t.is_alive())
 def test_expired_started_lease_never_replays(self):
  calls=[];e=self.engine(lambda *args:calls.append(1));c=e.create('Offline expired lease fixture',roles=['sentinel'])
  def expire(case):case['state']='running';case['tasks'][0].update(state='running',owner='lost',lease_until='2020-01-01T00:00:00+00:00')
  self.mutate(e,c['id'],expire);e.step(c['id']);out=e.get(c['id']);self.assertEqual(calls,[]);self.assertEqual(out['state'],'waiting_for_evidence')
  self.assertTrue(out['tasks'][0].get('indeterminate'))
  with self.assertRaises(ValueError):e.control(c['id'],'resume')
 def test_targeted_revision_resolves_and_keeps_original(self):
  def execute(role,task,ctx):
   out=self.answer(role,task,ctx)
   if role=='auditor' and task['revision']==0:out['issues']=[{'role':'sentinel','defect':'Missing exact original timestamp','expected_output':'Return original timestamp with source ID','correctable':True}]
   return out
  e=self.engine(execute);c=e.create('Offline revision fixture',roles=['sentinel'],context={'evidence_ids':['fixture:source']});final=self.drain(e,c['id'])
  self.assertEqual(final['state'],'completed');self.assertEqual(final['cycle'],2);self.assertGreaterEqual(len(final['tasks']),4)
  self.assertEqual(len(final['reviews']),2);self.assertTrue(any(t.get('parent_review_id') for t in final['tasks']));self.assertTrue(any(ev['event']=='revision_requested' for ev in final['events']))
 def test_custom_unanswered_subquestion_not_implicitly_answered(self):
  def execute(role,task,ctx):
   out=self.answer(role,task,ctx)
   if role=='sentinel':out['requirement_results']=[{'id':'one','status':'answered','reason':'First question only'}]
   return out
  e=self.engine(execute);c=e.create('Offline incomplete coverage fixture',roles=['sentinel'],requirements=[{'id':'one','question':'First question','role':'sentinel','requires_evidence':False},{'id':'two','question':'Second question','role':'sentinel','requires_evidence':False}])
  final=self.drain(e,c['id']);second=next(r for r in final['requirements'] if r['id']=='two');self.assertNotEqual(second['status'],'answered');self.assertNotEqual(final['state'],'completed')
 def test_repeated_failure_bound_counts_attempts(self):
  calls=[]
  def execute(role,task,ctx):calls.append(role);return {'status':'failed','summary':'Same offline tool failure','retryable':True,'error_code':'same'}
  e=self.engine(execute);c=e.create('Offline failure bound fixture',roles=['sentinel'],limits={'max_attempts_per_task':4,'max_repeated_failures':2});final=self.drain(e,c['id'])
  self.assertEqual(final['state'],'failed');self.assertLessEqual(len(calls),2)
 def test_async_final_receipts_count_once(self):
  def execute(role,task,ctx):
   if role=='sentinel' and not task.get('polling'):return {'status':'waiting_for_evidence','pending':True,'external_run_id':'offline-run','summary':'Awaiting injected result','next_poll_seconds':1}
   out=self.answer(role,task,ctx)
   if role=='sentinel':out['model_calls']=[{'response_id':'offline-receipt','usage':{'total_tokens':3}}]
   return out
  e=self.engine(execute);c=e.create('Offline async accounting fixture',roles=['sentinel'],allow_paid=True);e.step(c['id'])
  def due(case):case['tasks'][0]['next_poll_at']='2020-01-01T00:00:00+00:00'
  self.mutate(e,c['id'],due);final=self.drain(e,c['id'])
  self.assertEqual(final['metrics']['model_requests'],1);self.assertEqual(final['metrics']['reported_tokens'],3)

 def test_inflight_deadline_becomes_indeterminate_and_blocks_replay(self):
  entered=threading.Event();release=threading.Event()
  def execute(role,task,ctx):entered.set();release.wait(3);return self.answer(role,task,ctx)
  e=self.engine(execute);c=e.create('Offline deadline fixture',roles=['sentinel'],limits={'max_elapsed_seconds':1})
  e.step(c['id']);final=e.get(c['id']);release.set()
  self.assertEqual(final['state'],'failed');self.assertTrue(final['tasks'][0].get('indeterminate'))
  with self.assertRaises(ValueError):e.control(c['id'],'resume')
 def test_terminal_history_does_not_starve_new_case(self):
  calls=[]
  def execute(role,task,ctx):calls.append(ctx['case_id']);return self.answer(role,task,ctx)
  e=self.engine(execute)
  for _ in range(101):
   old=e.create('Offline history fixture',roles=['sentinel'])
   self.mutate(e,old['id'],lambda c:c.update(state='completed'))
  newest=e.create('Offline current fixture',roles=['sentinel']);e.step()
  self.assertEqual(calls,[newest['id']])
 def test_budget_blocked_role_does_not_suppress_deterministic_tasks(self):
  calls=[]
  def execute(role,task,ctx):
   calls.append(role)
   if role=='sentinel':return {'status':'budget_blocked','summary':'Offline paid allowance unavailable'}
   return self.answer(role,task,ctx)
  e=self.engine(execute);c=e.create('Offline budget isolation fixture',roles=['sentinel','quant'],context={'evidence_ids':['fixture:source']});final=self.drain(e,c['id'])
  self.assertIn('quant',calls);self.assertIn('auditor',calls);self.assertEqual(final['state'],'budget_blocked');self.assertIsNotNone(final['briefing'])
 def test_malformed_evidence_is_contained(self):
  def execute(role,task,ctx):return {'status':'completed','summary':'Malformed offline evidence','evidence_ids':123}
  e=self.engine(execute);c=e.create('Offline malformed evidence fixture',roles=['sentinel'])
  try:final=self.drain(e,c['id'])
  except Exception as exc:self.fail('Malformed output escaped the durable engine: '+type(exc).__name__)
  self.assertNotEqual(final['state'],'completed')

if __name__=='__main__':unittest.main(verbosity=2)
