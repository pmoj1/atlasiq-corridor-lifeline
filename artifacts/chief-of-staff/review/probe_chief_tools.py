"""Independent Chief/tool integration probes over explicitly synthetic cached fixtures."""
import sys,copy,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from corridor_lifeline.chief_of_staff import ChiefOfStaff
from corridor_lifeline.chief_tools import ChiefExecutor,capture_context,plan_requirements
from corridor_lifeline.mining_server import Store

class CachedLive:
 def __init__(self,records):self.records=records;self.requests=0;self.snapshots=0
 def snapshot(self,record_id=None):
  self.snapshots+=1
  return {'feed_context':{'records':copy.deepcopy(self.records),'selection':{'record_id':record_id}},'source_context':{'evidence':[]},'weather_context':{}}
 def request_investigation(self,*a,**kw):self.requests+=1;raise AssertionError('No paid work in deterministic probe')

def record(identity,layer,lon=120,lat=-25,status='current'):
 return {'id':identity,'layer':layer,'status':status,'name':'Offline fixture '+identity,'geometry':{'type':'Point','coordinates':[lon,lat]},'country_code':'AU' if lon==120 else 'US','source_url':'https://example.test/'+identity,'retrieved_at':datetime.now(timezone.utc).isoformat(),'observed_at':None,'rain_mm':3,'wind_kmh':15}

class ToolsIndependent(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.engines=[]
 def tearDown(self):
  for e in self.engines:e.close()
  self.tmp.cleanup()
 def service(self,records):return SimpleNamespace(store=Store(Path(self.tmp.name)/'state.db'),live_agents=CachedLive(records))
 def engine(self,service):
  e=ChiefOfStaff(service,executor=ChiefExecutor(service));self.engines.append(e);return e
 def drain(self,e,identity):
  for _ in range(50):
   e.step(identity);c=e.get(identity)
   if c['state'] not in ('queued','running','under_review','revision_requested'):return c
  return e.get(identity)
 def test_actual_all_tools_complete_synthetic_mine_and_reproduce_finance(self):
  service=self.service([record('flood','floods'),record('news','news'),record('road','roads'),record('forecast','weather')]);ctx=capture_context(service,'mine');roles,requirements=plan_requirements('mine')
  e=self.engine(service);case=e.create('Inspect synthetic resource scenario and available source context',roles=roles,requirements=requirements,context=ctx);out=self.drain(e,case['id'])
  self.assertEqual(out['state'],'completed_with_limitations');self.assertEqual(service.live_agents.requests,0)
  outputs=out['briefing']['specialists'];self.assertEqual(outputs['quant']['artifacts']['baseline']['exposure_aud'],240000)
  self.assertEqual(outputs['oracle']['artifacts']['sensitivity']['valid_cells'],9)
  self.assertIn('Synthetic',outputs['quant']['summary']);self.assertTrue(out['briefing']['human_review_required'])
 def test_missing_real_tool_evidence_triggers_one_targeted_recheck_then_gap(self):
  service=self.service([record('road','roads')]);ctx=capture_context(service,'global');roles,requirements=plan_requirements('global',['sentinel'])
  e=self.engine(service);case=e.create('Inspect missing environmental source coverage',roles=roles,requirements=requirements,context=ctx);out=self.drain(e,case['id'])
  self.assertEqual(out['state'],'waiting_for_evidence');self.assertEqual(out['cycle'],2)
  self.assertTrue(any(t['role']=='sentinel' and t['revision']==1 for t in out['tasks']));self.assertGreaterEqual(service.live_agents.snapshots,2)
  self.assertEqual(service.live_agents.requests,0);self.assertIsNotNone(out['briefing'])
 def test_australian_scope_excludes_non_australian_fixture_records(self):
  service=self.service([record('au-road','roads'),record('us-news','news',lon=-110,lat=35)])
  ctx=capture_context(service,'global',brief='Investigate Australia transport')
  self.assertEqual(ctx['geography'],'australia');self.assertEqual([r['id'] for r in ctx['snapshot']['feed_context']['records']],['au-road'])
 def test_custom_question_never_inherits_template_complete_answer(self):
  service=self.service([record('road','roads')]);ctx=capture_context(service,'global');e=self.engine(service)
  reqs=[{'id':'custom','role':'navigator','question':'Which mine is guaranteed safe to operate?','requires_evidence':True}]
  case=e.create('Unsupported custom operating question',roles=['navigator'],requirements=reqs,context=ctx);out=self.drain(e,case['id'])
  self.assertNotEqual(out['state'],'completed');self.assertNotEqual(out['requirements'][0]['status'],'answered');self.assertEqual(service.live_agents.requests,0)

if __name__=='__main__':unittest.main(verbosity=2)
