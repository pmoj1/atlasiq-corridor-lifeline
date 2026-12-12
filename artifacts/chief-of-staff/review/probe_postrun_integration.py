"""Post-run observer + actual specialist executor, injected immutable history only."""
import sys,json,copy,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from corridor_lifeline.mining_server import Store
from corridor_lifeline.chief_of_staff import ChiefOfStaff
from corridor_lifeline.chief_monitor import ChiefMonitor
from corridor_lifeline.chief_tools import ChiefExecutor
from probe_chief_tools import record
class RecordedOnly:
 def __init__(self,store):self.store=store;self.snapshot_calls=0;self.model_calls=0
 def get_run(self,identity):
  with self.store.connect() as db:return json.loads(db.execute('SELECT payload FROM live_agent_runs WHERE id=?',(identity,)).fetchone()[0])
 def snapshot(self,*a):self.snapshot_calls+=1;raise AssertionError('Historical source review must not replace its original evidence from current caches')
 def request_investigation(self,*a,**kw):self.model_calls+=1;raise AssertionError('No new paid work from historical review')
class PostRunIndependent(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();store=Store(Path(self.tmp.name)/'db')
  with store.connect() as db:db.execute('CREATE TABLE live_agent_runs(id TEXT PRIMARY KEY,fingerprint TEXT,status TEXT,started_at TEXT,payload TEXT)')
  self.recorded=RecordedOnly(store);self.service=SimpleNamespace(store=store,_live_agents=self.recorded,live_agents=self.recorded)
  self.engine=ChiefOfStaff(self.service,executor=ChiefExecutor(self.service));self.service._chief=self.engine;self.monitor=ChiefMonitor(self.service)
 def tearDown(self):self.monitor.close();self.engine.close();self.tmp.cleanup()
 def add(self,status,stale=False):
  snapshot={'as_of':'2026-12-01T00:00:00+00:00','feed_context':{'records':[record('original-env','floods',status='stale' if stale else 'current'),record('original-news','news'),record('original-road','roads'),record('original-weather','weather',status='stale' if stale else 'forecast')],'selection':{}},'source_context':{'evidence':[]}}
  run={'id':'historical-run','started_at':'2026-12-01T00:00:00+00:00','status':status,'snapshot':snapshot,'result':{'narrative':'Historical report value 3.','agents':[{'agent':'Sentinel','findings':[{'source_id':'original-env','finding':'Original report value 3.'}]}],'model_calls':[{'response_id':'historical-receipt','usage':{'total_tokens':7}}]}}
  with self.service.store.connect() as db:db.execute('INSERT INTO live_agent_runs VALUES(?,?,?,?,?)',(run['id'],'prior',status,run['started_at'],json.dumps(run)))
  return run
 def drain(self,identity):
  for _ in range(40):
   self.engine.step(identity);out=self.engine.get(identity)
   if out['state'] not in ('queued','running','under_review','revision_requested'):return out
  return self.engine.get(identity)
 def test_observer_to_executor_preserves_history_and_does_not_recharge_receipts(self):
  original=self.add('completed');self.monitor.check_once();identity=self.engine.list()['items'][0]['id'];out=self.drain(identity)
  self.assertEqual(out['context']['snapshot'],original['snapshot']);self.assertFalse(out['allow_paid']);self.assertEqual(out['metrics']['model_requests'],0);self.assertEqual(self.recorded.model_calls,0)
  sentinel=next(t for t in out['tasks'] if t['role']=='sentinel');self.assertEqual(len(sentinel['output']['linked_model_receipts']),1);self.assertEqual(sentinel['output']['execution_kind'],'historical_model_review')
  self.assertEqual(self.recorded.snapshot_calls,0)
 def test_failed_historical_revision_cannot_replace_original_source_context(self):
  original=self.add('error',True);self.monitor.check_once();identity=self.engine.list()['items'][0]['id'];out=self.drain(identity)
  self.assertEqual(out['context']['snapshot'],original['snapshot']);self.assertEqual(self.recorded.model_calls,0);self.assertEqual(self.recorded.snapshot_calls,0)
  self.assertNotEqual(out['state'],'completed')
if __name__=='__main__':unittest.main(verbosity=2)
