import copy
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
import socket
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
from corridor_lifeline import agent_dashboard as ad

NOW=datetime(2026,12,11,12,tzinfo=timezone.utc)
def feature(key,layer='news',status='current',source_id='gdelt-events'):
 return {'type':'Feature','id':key,'geometry':{'type':'Point','coordinates':[130,-20]},'properties':{'id':'different-property-id','name':'Record '+key,'layer':layer,'source':'Public provider','source_id':source_id,'source_url':'https://example.test/'+key,'retrieved_at':NOW.isoformat(),'observed_at':None,'ingested_at':NOW.isoformat(),'geometry_role':'machine_coded_news_location','temporal_state':'unconfirmed','status':status,'simulated':False}}
class Cached:
 def __init__(self,value):self.value=value;self.reads=0
 def status(self):self.reads+=1;return copy.deepcopy(self.value)
 def refresh(self):raise AssertionError('Dashboard must not refresh')
 def start(self):raise AssertionError('Dashboard must not start')
class Models:
 def __init__(self):
  self.checking=False;self.args=[];self.value={'status':'budget_blocked','enabled':False,'used_today':4,'max_runs_per_day':4,'worker_alive':True,'next_check_at':None,'error':'secret raw provider failure',
   'runs':[{'id':'real-run','status':'completed','started_at':NOW.isoformat(),'snapshot':{'private':'never expose'},'result':{'narrative':'private model text'},'api_key':'private key'}],
   'events':[{'id':7,'run_id':'real-run','stage':'completed','actor':'Auditor','tool':'actual_tool','message':'private raw trace','api_key':'private'}]}
 def status(self,include_snapshots=True):self.args.append(include_snapshots);return copy.deepcopy(self.value)
 def snapshot(self,*args):raise AssertionError('Dashboard must not mutate evidence coverage')
 def configure(self,*args):raise AssertionError('No model enabling')
class DashboardTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.net=patch.object(socket.socket,'connect',side_effect=AssertionError('Offline dashboard'));self.net.start()
 def tearDown(self):self.net.stop();self.tmp.cleanup()
 def service(self):
  s=SimpleNamespace(public_origin='',source_state={'evidence':[]},store=SimpleNamespace(path=Path(self.tmp.name)/'state.db'))
  s.global_intelligence=Cached({'status':'ok','enabled':True,'scheduler_alive':True,'events':{'features':[feature('usgs:actual','events')],'fetched_at':NOW.isoformat(),'status':'ok'},'australia':{'sites':[],'status':'not_checked'}})
  s.hazard_intelligence=Cached({'status':'partial','checking':True,'enabled':True,'scheduler_alive':True,'features':[feature('hazard:real','floods')],'layers':[{'coverage':'Provider affected areas only'}]})
  s.open_operations=Cached({'status':'stale','enabled':False,'features':[feature('road:real','roads','stale')],'error':'secret transport details'})
  s.news_intelligence=Cached({'status':'ok','features':[feature('gdelt:actual','news')],'layers':[{'coverage':'One bounded news export'}]})
  s.monitor=Cached({'status':'not_checked','enabled':False,'weather':None})
  s.live_agents=Models();return s
 def dashboard(self,service):
  with patch.object(ad,'utcnow',return_value=NOW):return ad.dashboard(service)
 def test_cached_totals_queue_provenance_and_no_model_or_fetch(self):
  service=self.service();before=copy.deepcopy(service.news_intelligence.value);out=self.dashboard(service)
  self.assertEqual(out['totals']['records'],4);self.assertEqual(out['totals']['queue_count'],4)
  self.assertEqual(out['totals']['by_layer']['news'],1);self.assertEqual(service.live_agents.args,[False])
  for name in ('global_intelligence','hazard_intelligence','open_operations','news_intelligence','monitor'):self.assertEqual(getattr(service,name).reads,1)
  record=next(r for r in out['queue'] if r['layer']=='news');self.assertEqual(record['id'],'gdelt:actual');self.assertEqual(record['source_url'],'https://example.test/gdelt:actual')
  self.assertEqual(record['analysis_status'],'not_assessed_by_dashboard');self.assertEqual(record['time_basis'],'ingested_at');self.assertIsNone(record['observed_at'])
  self.assertEqual(service.news_intelligence.value,before);json.dumps(out,allow_nan=False)
 def test_stale_checking_paused_and_budget_not_conflated(self):
  out=self.dashboard(self.service());collectors={c['id']:c for c in out['collectors']}
  self.assertTrue(collectors['hazards']['checking']);self.assertEqual(collectors['operations']['status'],'stale');self.assertFalse(collectors['operations']['enabled'])
  model=out['model_state'];self.assertEqual(model['status'],'budget_blocked');self.assertFalse(model['enabled']);self.assertEqual(model['used_today'],4);self.assertTrue(model['worker_alive'])
  road=next(r for r in out['queue'] if r['layer']=='roads');self.assertEqual(road['candidate_status'],'stale_or_unknown')
 def test_missing_and_lazy_services_not_initialized_by_dashboard(self):
  class Lazy:
   def __init__(self):self._live_agents=None;self._monitor=None;self._global_intelligence=None;self._hazard_intelligence=None;self._open_operations=None;self._news_intelligence=None
   @property
   def live_agents(self):raise AssertionError('No lazy creation')
   @property
   def monitor(self):raise AssertionError('No lazy creation')
  out=self.dashboard(Lazy());self.assertIsNone(out['totals']['records']);self.assertEqual(out['totals']['known_records'],0);self.assertEqual(out['totals']['unknown_collectors'],5)
  self.assertEqual(out['queue'],[]);self.assertEqual(out['model_state']['status'],'not_initialized');self.assertTrue(out['gaps'])
 def test_recent_records_metadata_only_and_no_secrets(self):
  out=self.dashboard(self.service());self.assertEqual(out['recent']['runs'][0]['id'],'real-run');self.assertEqual(out['recent']['events'][0]['id'],7)
  encoded=json.dumps(out);self.assertNotIn('secret',encoded);self.assertNotIn('private',encoded);self.assertNotIn('snapshot',encoded)
 def test_queue_balanced_bounded_and_public_vic_filtered(self):
  s=self.service();s.news_intelligence.value['features']=[feature('news:'+str(i),'news') for i in range(200)]
  s.hazard_intelligence.value['features']=[feature('h:'+str(i),'fires') for i in range(100)]+[feature('vic:restricted','floods',source_id='vic')]
  s.public_origin='https://example.test';out=self.dashboard(s);self.assertEqual(len(out['queue']),20)
  self.assertTrue(any(r['layer']=='roads' for r in out['queue']));self.assertTrue(any(r['layer']=='news' for r in out['queue']));self.assertNotIn('vic:restricted',json.dumps(out))
  self.assertTrue(all(r['simulated'] is False for r in out['queue']))
 def test_worker_heartbeat_fresh_stale_stopped_invalid(self):
  s=self.service();p=Path(self.tmp.name)/'workflow-worker-status.json'
  p.write_text(json.dumps({'status':'running','checked_at':NOW.isoformat(),'private':'secret'}));worker=self.dashboard(s)['workflow_worker'];self.assertEqual(worker['status'],'running');self.assertTrue(worker['heartbeat_fresh']);self.assertNotIn('private',json.dumps(worker))
  p.write_text(json.dumps({'status':'running','checked_at':(NOW-timedelta(seconds=11)).isoformat()}));worker=self.dashboard(s)['workflow_worker'];self.assertEqual(worker['status'],'stale');self.assertFalse(worker['heartbeat_fresh'])
  p.write_text(json.dumps({'status':'stopped','checked_at':(NOW-timedelta(days=1)).isoformat()}));self.assertEqual(self.dashboard(s)['workflow_worker']['status'],'stopped')
  p.write_text('{bad');self.assertEqual(self.dashboard(s)['workflow_worker']['status'],'invalid')
 def test_malformed_or_failed_cached_provider_visible_without_exception_details(self):
  s=self.service();s.global_intelligence.value={'status':'ok','events':None};s.open_operations.status=lambda:(_ for _ in ()).throw(OSError('secret key'))
  out=self.dashboard(s);self.assertIsNone(out['totals']['records']);self.assertEqual(out['totals']['unknown_collectors'],2);self.assertNotIn('secret key',json.dumps(out))
