"""Offline independent boundary probes; real temporary SQLite, injected provider."""
import sys,json,tempfile,sqlite3,socket
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from test_mining_live_agents import Service
from corridor_lifeline.mining_live_agents import LiveAgents
results=[]
with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket,'connect',side_effect=AssertionError('No network permitted')):
 service=Service(Path(tmp)/'ledger.db'); calls=[]
 def provider(snapshot,on_event=None):
  calls.append(snapshot)
  return {'status':'completed','narrative':'Offline injected result','model_calls':[{'response_id':'independent-receipt','model':'fixture','usage':{'total_tokens':3}}]}
 agent=LiveAgents(service,ai_fn=provider,configuration_fn=lambda:{'configured':True,'model':'fixture'})
 agent.max_runs_per_day=1; agent.enabled=True; save=agent._save_run
 def broken(run):
  if run['status']=='completed': raise sqlite3.OperationalError('private disk detail')
  save(run)
 with patch.object(agent,'_save_run',side_effect=broken): agent._check()
 state=agent.status(); assert len(calls)==1 and state['persistence_pending'] and state['used_today']==1
 results.append({'probe':'Post-provider final save failure','pass':True,'status':state['status'],'calls':len(calls),'pending':state['persistence_pending']})
 agent._check(); state=agent.status()
 assert len(calls)==1 and not state['persistence_pending'] and state['status']=='budget_blocked'
 assert state['last_run']['result']['model_calls'][0]['response_id']=='independent-receipt'
 results.append({'probe':'Flush completed result BEFORE cap check without replay','pass':True,'calls':len(calls),'status':state['status'],'receipt':state['last_run']['result']['model_calls']})
 agent.stop(); restarted=LiveAgents(service,ai_fn=provider,configuration_fn=lambda:{'configured':True})
 assert not restarted.status()['enabled']; restarted.enabled=True; restarted._check(); assert len(calls)==1
 results.append({'probe':'Restart disabled and cap/deduplication prevents replay','pass':True,'calls':len(calls)})
 with patch.object(service.store,'connect',side_effect=sqlite3.OperationalError('private disk detail')):
  restarted._check(); state=restarted.status()
  assert state['used_today'] is None and len(calls)==1 and 'private disk' not in json.dumps(state)
 results.append({'probe':'Unavailable attempt ledger is unknown and blocks provider','pass':True,'used_today':state['used_today'],'calls':len(calls)})
 restarted.stop()
print(json.dumps({'boundary':'real isolated SQLite; injected model callback; sockets prohibited','results':results},indent=2))
