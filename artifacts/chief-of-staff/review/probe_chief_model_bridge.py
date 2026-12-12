"""Actual Chief -> shared LiveAgents cancellation with injected Responses transport."""
import sys,tempfile,threading,time,copy,os,unittest,hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from corridor_lifeline.chief_of_staff import ChiefOfStaff
from corridor_lifeline.chief_tools import ChiefExecutor,plan_requirements
from corridor_lifeline.mining_live_agents import LiveAgents
from corridor_lifeline.mining_server import Store
from corridor_lifeline.mining_ai import analyze_live_feed
from probe_model_budget import BudgetIndependent
class BridgeIndependent(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.service=SimpleNamespace(store=Store(Path(self.tmp.name)/'db'),lock=threading.Lock())
  self.calls=[];self.entered=threading.Event();self.release=threading.Event()
  self.snapshot=BudgetIndependent().snapshot();self.snapshot['feed_context']['usable_current']=True
  normal_provider=BudgetIndependent().provider(self.calls)
  def provider(payload):
   if not self.calls:self.entered.set();self.release.wait(3)
   return normal_provider(payload)
  def analyze(snapshot,on_event=None):return analyze_live_feed(snapshot,on_event=on_event,request_fn=provider)
  self.live=LiveAgents(self.service,ai_fn=analyze,configuration_fn=lambda:{'configured':True,'model':'offline-model'})
  self.service.live_agents=self.live;self.live._snapshot=lambda record_id=None:copy.deepcopy(self.snapshot)
  self.engine=ChiefOfStaff(self.service,executor=ChiefExecutor(self.service));self.service._chief=self.engine
  self.env=patch.dict(os.environ,{'OPENAI_API_KEY':'offline-fake-not-transmitted','OPENAI_MODEL':'offline-model'});self.env.start()
 def tearDown(self):self.release.set();self.engine.close();self.live.stop();self.env.stop();self.tmp.cleanup()
 def case(self):
  roles,requirements=plan_requirements('global',['sentinel'])
  return self.engine.create('Inspect the recorded source:test source facts',roles=roles,requirements=requirements,allow_paid=True,context={'snapshot':self.snapshot,'evidence_ids':['source:test'],'scope':'global','captured_at':'2026-12-12T00:00:00+00:00','record_id':None})
 def test_pause_stops_later_requests_and_retains_first_receipt(self):
  c=self.case();self.engine.step(c['id']);self.assertTrue(self.entered.wait(1));self.engine.control(c['id'],'pause');self.release.set()
  until=time.monotonic()+2
  run_id=hashlib.sha256(('atlasiq-chief:'+c['id']).encode()).hexdigest()[:32]
  while time.monotonic()<until:
   run=self.live.get_run(run_id)
   if run['status']!='running':break
   time.sleep(.01)
  self.assertEqual(run['status'],'error');self.assertEqual(len(self.calls),1);self.assertEqual(len(run['result']['model_calls']),1);self.assertEqual(self.live._used_today(),1)
  self.assertEqual(self.engine.get(c['id'])['state'],'paused')
 def test_cancel_queued_handoff_prevents_provider_entry(self):
  c=self.case()
  with patch.object(self.live,'start',return_value={}):self.engine.step(c['id'])
  queued=copy.copy(self.live._manual_request);self.engine.control(c['id'],'cancel')
  self.live._check(manual=True,record_id=queued['record_id'],request_id=queued['id'],investigation_brief=queued.get('investigation_brief'),token_budget=queued.get('token_budget'),request_guard=queued.get('request_guard'))
  self.assertEqual(self.calls,[]);self.assertEqual(self.live._used_today(),0);self.assertEqual(self.engine.get(c['id'])['state'],'cancelled')
if __name__=='__main__':unittest.main(verbosity=2)
