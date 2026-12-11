import copy
import json
from pathlib import Path
import socket
import unittest
from unittest.mock import patch
import test_agent_dashboard as fixtures
NOW=fixtures.NOW
from corridor_lifeline.office_state import office_state

class OfficeTests(unittest.TestCase):
 # Reuse fixture helpers without rediscovering their unrelated test cases.
 setUp=fixtures.DashboardTests.setUp
 tearDown=fixtures.DashboardTests.tearDown
 service=fixtures.DashboardTests.service
 def connection(self,s):
  s.live_agents.connection_status=lambda:{'configured':True,'verified':True,'model':'actual-returned-model','verification_status':'verified_current_process','api_key':'SECRET'}
  return s
 def output(self,s):
  with patch('corridor_lifeline.agent_dashboard.utcnow',return_value=NOW):return office_state(s)
 def test_idle_paused_capped_and_unsupported_roles_honest(self):
  s=self.connection(self.service());out=self.output(s);roles={a['name']:a for a in out['agents']}
  self.assertEqual(len(roles),9);self.assertEqual(roles['Sentinel']['status'],'capped');self.assertEqual(roles['Auditor']['status'],'capped')
  self.assertEqual(roles['Vanguard']['status'],'unavailable');self.assertFalse(roles['Vanguard']['supported'])
  s.live_agents.value.update(status='disabled',used_today=1);out=self.output(s)
  self.assertTrue(all(a['status']!='working' for a in out['agents']));self.assertEqual(next(a for a in out['agents'] if a['name']=='Sentinel')['status'],'idle')
 def test_only_actual_running_actor_working_read_tool_completion_not_model_end(self):
  s=self.connection(self.service());s.live_agents.checking=True
  run={'id':'run-current','status':'running','started_at':NOW.isoformat()};s.live_agents.value.update(status='running',used_today=1,last_run=run,runs=[run])
  s.live_agents.value['events']=[{'id':1,'run_id':'run-current','actor':'Sentinel','tool':'model_request','stage':'tool_started','status':'running','at':NOW.isoformat()},
   {'id':2,'run_id':'run-current','actor':'Sentinel','tool':'read_live_feed','stage':'tool_started','status':'running'},
   {'id':3,'run_id':'run-current','actor':'Sentinel','tool':'read_live_feed','stage':'tool_completed','status':'completed'}]
  roles={a['name']:a for a in self.output(s)['agents']};self.assertEqual(roles['Sentinel']['status'],'working');self.assertEqual(roles['Auditor']['status'],'idle');self.assertEqual(roles['Atlas Prime']['status'],'working')
  s.live_agents.value['events'].append({'id':4,'run_id':'run-current','actor':'Sentinel','tool':'model_request','stage':'tool_completed','status':'completed'})
  s.live_agents.value['events'].append({'id':5,'run_id':'run-current','actor':'Auditor','tool':'model_request','stage':'tool_started','status':'running'})
  roles={a['name']:a for a in self.output(s)['agents']};self.assertEqual(roles['Sentinel']['status'],'idle');self.assertEqual(roles['Auditor']['status'],'working')
 def test_historical_started_event_never_turns_completed_or_idle_role_working(self):
  s=self.connection(self.service());s.live_agents.value.update(status='waiting_for_change',used_today=1,last_run={'id':'old','status':'completed'})
  s.live_agents.value['events']=[{'id':1,'run_id':'old','actor':'Sentinel','tool':'model_request','stage':'tool_started','status':'running'}]
  out=self.output(s);self.assertFalse(any(a['status']=='working' for a in out['agents']))
  s.live_agents.value['last_run']={'id':'new','status':'running'};s.live_agents.checking=True
  out=self.output(s);self.assertEqual(next(a for a in out['agents'] if a['name']=='Sentinel')['status'],'idle')
 def test_connection_no_secret_sources_and_snapshot_no_claude_capabilities(self):
  s=self.connection(self.service());out=self.output(s);encoded=json.dumps(out)
  self.assertTrue(out['connection']['verified']);self.assertEqual(out['connection']['model'],'actual-returned-model');self.assertNotIn('SECRET',encoded);self.assertNotIn('private',encoded)
  self.assertEqual(out['snapshot']['sessions'],[]);self.assertEqual(out['snapshot']['mcpServers'],[]);self.assertEqual(out['snapshot']['pendingPermissions'],[])
  self.assertNotIn('uiToken',out['snapshot']);self.assertNotIn('health',out['snapshot']);self.assertEqual(out['transport']['read_only'],True)
  source=next(r for r in out['sources'] if r['layer']=='news');self.assertEqual(source['id'],'gdelt:actual');self.assertEqual(source['scope'],'current_cached_candidate')
  self.assertEqual(out['runs'][0]['provenance_path'],'/api/v1/live-agents/runs/real-run/provenance')
 def test_missing_services_and_failed_connection_no_fabricated_verified(self):
  class Empty:pass
  out=self.output(Empty());self.assertFalse(out['connection']['verified']);self.assertTrue(all(a['status']!='working' for a in out['agents']));self.assertEqual(out['events'],[])
  s=self.service();s.live_agents.connection_status=lambda:(_ for _ in ()).throw(OSError('private key'))
  out=self.output(s);self.assertFalse(out['connection']['verified']);self.assertIsNone(out['connection']['configured']);self.assertNotIn('private key',json.dumps(out))
 def test_no_refresh_models_snapshot_mutations_and_bounded_events_runs(self):
  s=self.connection(self.service());s.live_agents.value['events']=[{'id':i,'run_id':'r','actor':'Auditor','tool':'tool','stage':'completed','status':'completed'} for i in range(150)]
  s.live_agents.value['runs']=[{'id':'r'+str(i),'status':'completed','result':{'model_calls':[{'response_id':'actual'}]},'snapshot':{'secret':'hidden'}} for i in range(15)]
  before=copy.deepcopy(s.live_agents.value);out=self.output(s)
  self.assertLessEqual(len(out['events']),50);self.assertLessEqual(len(out['runs']),10);self.assertEqual(out['runs'][0]['provider_receipt_count'],1);self.assertEqual(s.live_agents.value,before)
  self.assertTrue(all(arg is False for arg in s.live_agents.args));json.dumps(out,allow_nan=False)
 def test_source_provenance_cap_independent_of_dashboard_queue_size(self):
  s=self.connection(self.service());base=self.output(s)['atlas']
  sample=copy.deepcopy(base['queue'][0]);base['queue']=[dict(sample,id='source:'+str(i)) for i in range(100)]
  with patch('corridor_lifeline.office_state.dashboard',return_value=base):out=office_state(s)
  self.assertEqual(len(out['sources']),20);self.assertEqual(out['sources'][-1]['id'],'source:19')
 def test_real_sqlite_event_order_and_actual_role_names_drive_lifecycle(self):
  import threading
  from test_live_feed_evidence import service as live_service
  from corridor_lifeline.mining_live_agents import LiveAgents
  s=live_service(Path(self.tmp.name)/'live.db');one=threading.Event();two=threading.Event();release_one=threading.Event();release_two=threading.Event()
  def callback(snapshot,on_event=None):
   on_event({'stage':'tool_started','status':'running','actor':'Sentinel operational-intelligence analyst','tool':'model_request'})
   on_event({'stage':'tool_started','status':'running','actor':'Sentinel operational-intelligence analyst','tool':'read_live_feed'})
   on_event({'stage':'tool_completed','status':'completed','actor':'Sentinel operational-intelligence analyst','tool':'read_live_feed'})
   one.set();release_one.wait(2)
   on_event({'stage':'tool_completed','status':'completed','actor':'Sentinel operational-intelligence analyst','tool':'model_request'})
   on_event({'stage':'tool_started','status':'running','actor':'Auditor evidence reviewer','tool':'model_request'})
   two.set();release_two.wait(2)
   on_event({'stage':'tool_completed','status':'completed','actor':'Auditor evidence reviewer','tool':'model_request'})
   return {'status':'completed','model_calls':[]}
  agent=LiveAgents(s,ai_fn=callback,configuration_fn=lambda:{'configured':True});s.live_agents=agent
  agent.connection_status=lambda:{'configured':True,'verified':False,'model':'injected-test','verification_status':'unverified_current_process'}
  try:
   response=agent.request_investigation('gdelt:1');self.assertTrue(response['accepted']);self.assertTrue(one.wait(2))
   out=self.output(s);roles={a['name']:a for a in out['agents']}
   self.assertEqual(roles['Sentinel']['status'],'working');self.assertEqual(roles['Auditor']['status'],'idle')
   self.assertEqual(roles['Sentinel']['event']['actor'],'Sentinel operational-intelligence analyst')
   ids=[e['id'] for e in out['events']];self.assertEqual(ids,sorted(ids))
   release_one.set();self.assertTrue(two.wait(2));roles={a['name']:a for a in self.output(s)['agents']}
   self.assertEqual(roles['Auditor']['status'],'working');self.assertEqual(roles['Sentinel']['status'],'idle')
   self.assertTrue(all(a['status']=='unavailable' for a in roles.values() if not a['supported']))
   release_two.set()
   with agent.condition:self.assertTrue(agent.condition.wait_for(lambda:not agent.checking,timeout=2))
   self.assertFalse(any(a['status']=='working' for a in self.output(s)['agents']))
  finally:release_one.set();release_two.set();agent.stop()
