"""Budget integrity in real temporary SQLite; injected callbacks, no paid calls."""
from datetime import timedelta
import json
from pathlib import Path
import socket
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from corridor_lifeline.mining_live_agents import LiveAgents
from test_live_feed_evidence import service,NOW

class LimitTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.service=service(Path(self.tmp.name)/'state.db');self.agents=[];self.calls=[]
  self.net=patch.object(socket.socket,'connect',side_effect=AssertionError('Offline limit verification'));self.net.start()
  self.clock=patch('corridor_lifeline.mining_live_agents.utcnow',return_value=NOW);self.clock.start()
 def tearDown(self):
  for agent in self.agents:agent.stop()
  self.clock.stop();self.net.stop();self.tmp.cleanup()
 def model(self,snapshot,on_event=None):
  self.calls.append(snapshot)
  return {'status':'completed','narrative':'Injected limit fixture','model_calls':[{'response_id':'mock_receipt','model':'mock','usage':{}}]}
 def agent(self):
  agent=LiveAgents(self.service,ai_fn=self.model,configuration_fn=lambda:{'configured':True});self.agents.append(agent);return agent
 def failures(self,agent,count=2):
  for i in range(count):agent._save_run({'id':'failed-'+str(i),'fingerprint':'fixture-failure-'+str(i),'status':'error','started_at':(NOW-timedelta(minutes=5)).isoformat(),'finished_at':(NOW-timedelta(minutes=3)).isoformat(),'provider_attempted':True,'result':{'model_calls':[]}})
 def wait(self,agent):
  with agent.condition:self.assertTrue(agent.condition.wait_for(lambda:not agent.checking and agent._manual_request is None,timeout=3))
 def ledger(self):
  with self.service.store.connect() as db:return list(db.execute('SELECT id,status,payload FROM live_agent_runs ORDER BY id'))
 def test_increase_keeps_two_failures_then_manual_and_restart_cap(self):
  agent=self.agent();agent.configure(False,2);self.failures(agent);before=self.ledger()
  self.assertEqual(agent.request_investigation()['status'],'budget_blocked')
  agent.configure(False,4);self.assertEqual(self.ledger(),before);self.assertEqual(agent.status()['used_today'],2)
  result=agent.request_investigation('gdelt:1');self.assertTrue(result['accepted']);self.wait(agent)
  self.assertFalse(agent.enabled);self.assertEqual(len(self.calls),1);self.assertEqual(agent.status()['used_today'],3)
  agent.stop();restored=self.agent();self.assertEqual(restored.max_runs_per_day,4);self.assertEqual(restored.status()['used_today'],3);self.assertFalse(restored.enabled)
  duplicate=restored.request_investigation('gdelt:1');self.assertFalse(duplicate['accepted']);self.assertEqual(duplicate['status'],'unchanged');self.assertEqual(duplicate['run_id'],result['run_id']);self.assertEqual(len(self.calls),1)
 def test_failure_to_save_limit_restores_old_limit_and_blocks_until_saved(self):
  agent=self.agent();agent.configure(False,2);self.failures(agent)
  with patch.object(agent,'_save_settings',side_effect=sqlite3.OperationalError('private disk failure')):
   with self.assertRaises(ValueError):agent.configure(False,4)
  self.assertEqual(agent.max_runs_per_day,2);self.assertFalse(agent.enabled);self.assertEqual(agent.status()['used_today'],2)
  self.assertEqual(agent.request_investigation()['status'],'storage_error');agent._check(manual=True);self.assertEqual(self.calls,[])
  with self.service.store.connect() as db:settings=json.loads(db.execute("SELECT payload FROM live_agent_settings WHERE id='default'").fetchone()[0])
  self.assertEqual(settings['max_runs_per_day'],2);self.assertNotIn('private disk',json.dumps(agent.status()))
  agent.configure(False,4);self.assertEqual(agent.status()['used_today'],2);self.assertTrue(agent.request_investigation('gdelt:1')['accepted']);self.wait(agent);self.assertEqual(len(self.calls),1)
 def test_configuration_event_failure_rolls_back_settings_atomically(self):
  agent=self.agent();agent.configure(False,2)
  with patch.object(agent,'_event',side_effect=sqlite3.OperationalError('private event failure')):
   with self.assertRaises(ValueError):agent.configure(False,4)
  self.assertEqual(agent.max_runs_per_day,2)
  with self.service.store.connect() as db:settings=json.loads(db.execute("SELECT payload FROM live_agent_settings WHERE id='default'").fetchone()[0])
  self.assertEqual(settings['max_runs_per_day'],2);self.assertFalse(settings['enabled']);self.assertEqual(self.calls,[])
 def test_unknown_ledger_blocks_manual_and_background_no_zero_budget(self):
  agent=self.agent();self.failures(agent)
  with patch.object(self.service.store,'connect',side_effect=sqlite3.OperationalError('private database outage')):
   self.assertIsNone(agent.status()['used_today'])
   with self.assertRaises(sqlite3.Error):agent.request_investigation('gdelt:1')
   agent._check(manual=True);self.assertEqual(self.calls,[]);self.assertEqual(agent.state,'storage_error')
  self.assertEqual(agent.status()['used_today'],2)
 def test_cap_reduction_and_next_utc_day_preserve_history_dedupe(self):
  agent=self.agent();agent.configure(False,4);self.failures(agent);before=self.ledger()
  agent.configure(False,1);self.assertEqual(agent.request_investigation()['status'],'budget_blocked');self.assertEqual(self.ledger(),before)
  with patch('corridor_lifeline.mining_live_agents.utcnow',return_value=NOW+timedelta(days=1)):
   self.assertEqual(agent.status()['used_today'],0);self.assertEqual(self.ledger(),before)
 def test_invalid_new_limits_do_not_mutate_settings_or_enable(self):
  agent=self.agent();agent.configure(False,4)
  for value in (True,0,25,4.5,'4'):
   with self.assertRaises(ValueError):agent.configure(True,value)
  self.assertFalse(agent.enabled);self.assertEqual(agent.max_runs_per_day,4);self.assertEqual(self.calls,[])
 def test_freshness_only_changes_same_hash_factual_changes_different(self):
  import copy
  from corridor_lifeline.mining_live_agents import content_fingerprint
  base={'weather_context':{'weather':{'model':'AIFS','sites':[{'hours':[{'time':NOW.isoformat(),'rain_mm':4}]}]}},
   'source_context':{'evidence':[{'id':'usgs:1','health':'current','observed_at':NOW.isoformat()}]},
   'feed_context':{'records':[{'id':'air:1','layer':'aircraft','status':'current','retrieval_health':'current','retrieved_at':NOW.isoformat(),
      'provider_status':'reported','provider_action':'monitor','observed_at':NOW.isoformat(),'event_date':'2025-12-11','geometry':{'type':'Point','coordinates':[115,-32]}}],
    'sources':[{'id':'aircraft','status':'ok','gaps':[]}],'selection':{'record_id':None,'usable_current':True},'usable_current':True}}
  changed=copy.deepcopy(base);record=changed['feed_context']['records'][0];record.update(status='stale',retrieval_health='stale',age_seconds=121,error='old sample',retrieved_at='2026-12-11T15:00:00Z')
  changed['feed_context']['sources'][0].update(status='stale',gaps=['Old aircraft sample']);changed['feed_context']['usable_current']=False;changed['source_context']['evidence'][0]['health']='stale'
  self.assertEqual(content_fingerprint(base),content_fingerprint(changed))
  for field,value in [('observed_at','2026-12-11T15:00:00Z'),('provider_action','closure reported'),('provider_status','cancelled'),('event_date','2026-12-11'),('geometry',{'type':'Point','coordinates':[116,-32]})]:
   different=copy.deepcopy(base);different['feed_context']['records'][0][field]=value
   self.assertNotEqual(content_fingerprint(base),content_fingerprint(different),field)
  changed=copy.deepcopy(base);changed['weather_context']['weather']['sites'][0]['hours'][0]['rain_mm']=5
  self.assertNotEqual(content_fingerprint(base),content_fingerprint(changed))
  changed=copy.deepcopy(base);changed['feed_context']['selection']['record_id']='air:1'
  self.assertNotEqual(content_fingerprint(base),content_fingerprint(changed))
 def test_old_hash_completed_and_indeterminate_snapshots_not_replayed(self):
  for status in ('completed','indeterminate'):
   with self.subTest(status=status):
    # Each status gets its own isolated service/database.
    self.service=service(Path(self.tmp.name)/(status+'.db'));agent=self.agent()
    snapshot=agent.snapshot('gdelt:1')
    old={'id':'legacy-'+status,'fingerprint':'old-v1-transport-sensitive-hash','status':status,
      'started_at':(NOW-timedelta(minutes=3)).isoformat(),'finished_at':(NOW-timedelta(minutes=2)).isoformat(),
      'snapshot':snapshot,'provider_attempted':True,'result':{'model_calls':[]}}
    agent._save_run(old);before=self.ledger()
    response=agent.request_investigation('gdelt:1');self.assertFalse(response['accepted']);self.assertEqual(response['status'],'unchanged');self.assertEqual(response['run_id'],old['id'])
    agent._check(manual=True,record_id='gdelt:1');self.assertEqual(self.calls,[]);self.assertEqual(self.ledger(),before);self.assertEqual(agent.status()['used_today'],1)
 def test_stale_gating_still_blocks_after_health_removed_from_hash(self):
  agent=self.agent();self.service.news_intelligence.value['features'][0]['properties']['status']='stale'
  response=agent.request_investigation('gdelt:1');self.assertFalse(response['accepted']);self.assertEqual(response['status'],'blocked');self.assertEqual(self.calls,[]);self.assertEqual(agent.status()['used_today'],0)
 def test_aircraft_current_to_stale_does_not_spend_another_attempt(self):
  from test_live_feed_evidence import Cache,feature
  self.service.open_operations=Cache([feature('plane:'+str(i),'aircraft') for i in range(8)])
  agent=self.agent();agent.enabled=True;agent._check()
  self.assertEqual(len(self.calls),1);before=self.ledger()
  for aircraft in self.service.open_operations.value['features']:aircraft['properties']['status']='stale'
  self.service.open_operations.value['sources'][0]['status']='stale'
  agent._check()
  self.assertEqual(agent.state,'waiting_for_change');self.assertEqual(len(self.calls),1);self.assertEqual(agent.status()['used_today'],1);self.assertEqual(self.ledger(),before)
  # A genuine change to an original observation remains a different input.
  self.service.open_operations.value['features'][0]['properties']['observed_at']=NOW.isoformat()
  agent._check();self.assertEqual(len(self.calls),2);self.assertEqual(agent.status()['used_today'],2)
