"""Offline isolated real-worker probes. No browser or paid provider."""
import copy,json,os,socket,sqlite3,sys,tempfile,threading
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[4];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from test_mining_live_agents import Service
from corridor_lifeline.mining_live_agents import LiveAgents
from corridor_lifeline.mining_ai import investigate_with_ai
out={'safety':'Temporary SQLite only; fake model callback; socket connections forbidden; no frontend.'}
with tempfile.TemporaryDirectory(prefix='atlasiq-backend-audit-security-') as tmp,patch.object(socket.socket,'connect',side_effect=AssertionError('No network')):
 service=Service(Path(tmp)/'state.db');completed=threading.Event();calls=[]
 def provider(snapshot,on_event=None):
  calls.append(True);completed.set();return {'status':'completed','narrative':'Explicit injected provider test fixture'}
 agent=LiveAgents(service,interval_seconds=.05,ai_fn=provider,configuration_fn=lambda:{'configured':True,'model':'injected-offline'})
 agent.configure(True,1);ran=completed.wait(2);agent.configure(False,1);agent.stop()
 out['headless_success']={'callback_ran':ran,'model_callback_count':len(calls),'thread_alive_after_stop':agent.thread.is_alive(),'saved_runs':len(agent.status()['runs']),'used_today':agent.status()['used_today']}
 # New isolated DB/worker: persistent run-write failure must not silently kill scheduling.
 service=Service(Path(tmp)/'outage.db');failed=threading.Event();errors=[]
 def hook(args):errors.append(args.exc_type.__name__);failed.set()
 agent=LiveAgents(service,interval_seconds=.05,ai_fn=provider,configuration_fn=lambda:{'configured':True,'model':'injected-offline'})
 with patch.object(threading,'excepthook',hook),patch.object(agent,'_save_run',side_effect=sqlite3.OperationalError('simulated unavailable storage')):
  agent.configure(True,1);worker_raised=failed.wait(2)
 agent.configure(False,1);agent.configure(True,1)
 status=agent.status()
 out['run_write_outage_recovery']={'unhandled_worker_exception':worker_raised,'exception_types':errors,'thread_alive_after_storage_restored_and_reenable':agent.thread.is_alive(),'reported_enabled':status['enabled'],'reported_status':status['status'],'model_callback_count_for_this_worker':len(calls)-1,'recovered':agent.thread.is_alive()}
 agent.stop()
 # Manual path receives actual mock receipt metadata, but output currently discards it.
 responses=[]
 def manual(payload):
  responses.append(True)
  base={'id':'mock-response-'+str(len(responses)),'model':'injected-offline','usage':{'total_tokens':123}}
  if len(responses)==1:return {**base,'output':[{'type':'function_call','name':name,'arguments':'{}','call_id':name}for name in ('get_continuity_assessment','get_source_evidence')]}
  return {**base,'output':[{'type':'message','content':[{'type':'output_text','text':'Synthetic scenario only; human review required.'}]}]}
 with patch.dict(os.environ,{'OPENAI_API_KEY':'offline-fake','OPENAI_MODEL':'injected-offline'}):r=investigate_with_ai({'comparison':{},'mode':'synthetic'},[],request_fn=manual)
 out['manual_receipt_preservation']={'status':r['status'],'provider_response_count':len(responses),'returned_model_calls':r.get('model_calls'),'returned_keys':sorted(r),'response_id_preserved':'mock-response' in json.dumps(r),'usage_preserved':'total_tokens' in json.dumps(r)}
Path('artifacts/backend-audit/remediation/security-ai/initial-repro-after-repair.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out,indent=2))
