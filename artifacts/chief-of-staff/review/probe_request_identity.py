"""Independent offline tests for new Chief-to-existing-model identity handoff."""
import sys
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'tests'))
from test_mining_live_agents import Service
from corridor_lifeline.mining_live_agents import LiveAgents

class IdentityHandoff(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.service=Service(Path(self.tmp.name)/'db.sqlite3');self.calls=[]
  self.agent=LiveAgents(self.service,ai_fn=self.model,configuration_fn=lambda:{'configured':True,'model':'offline-test'})
 def model(self,snapshot,on_event=None):
  self.calls.append(snapshot)
  return {'status':'completed','narrative':'Offline injected result','model_calls':[]}
 def tearDown(self):self.agent.stop();self.tmp.cleanup()
 def test_queued_identity_is_stable_and_repeat_does_not_call_or_count(self):
  request_id='a'*32
  with patch.object(self.agent,'start',return_value={}):
   first=self.agent.request_investigation(request_id=request_id)
   second=self.agent.request_investigation(request_id=request_id)
  self.assertEqual(first['run_id'],request_id);self.assertEqual(second['run_id'],request_id)
  self.assertEqual(second['status'],'queued');self.assertEqual(self.agent._used_today(),0);self.assertEqual(self.calls,[])
  self.agent._check(manual=True,request_id=request_id)
  self.assertEqual(self.agent._used_today(),1);self.assertEqual(len(self.calls),1)
  repeat=self.agent.request_investigation(request_id=request_id)
  self.assertEqual(repeat['status'],'existing');self.assertEqual(repeat['execution_status'],'completed')
  self.assertEqual(self.agent._used_today(),1);self.assertEqual(len(self.calls),1)
 def test_invalid_identity_rejected_before_execution(self):
  for value in ('','a'*31,'A'*32,'g'*32,False,123):
   with self.assertRaises(ValueError):self.agent.request_investigation(request_id=value)
  self.assertEqual(self.agent._used_today(),0);self.assertEqual(self.calls,[])
 def test_failed_prior_identity_not_retried(self):
  run={'id':'b'*32,'fingerprint':'prior','status':'error','started_at':'2026-12-12T00:00:00+00:00','result':None}
  self.agent._save_run(run)
  result=self.agent.request_investigation(request_id='b'*32)
  self.assertEqual(result['status'],'existing');self.assertEqual(result['execution_status'],'error')
  self.assertEqual(self.calls,[])

if __name__=='__main__':unittest.main(verbosity=2)
