"""Actual deterministic DAG + separate CLI process, no frontend or providers."""
import copy,json,os,socket,subprocess,sys,tempfile
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from corridor_lifeline.mining_server import Store
from corridor_lifeline.mining import demo_scenario
from corridor_lifeline.workflow_engine import WorkflowEngine
from corridor_lifeline.workflow_templates import templates
class Service:
 def __init__(self,path):self.store=Store(path/'mining.sqlite3')
out={'scope':'Real isolated SQLite, actual deterministic engine, separate workflow_worker subprocess; no frontend, network, AI or notifications. Schedule due time advanced in test DB instead of waiting60seconds.'}
env={k:v for k,v in os.environ.items()if k not in ('OPENAI_API_KEY','OPENAI_MODEL')}
with tempfile.TemporaryDirectory(prefix='atlasiq-workflow-headless-')as tmp,patch.object(socket.socket,'connect',side_effect=AssertionError('Network forbidden')):
 folder=Path(tmp);service=Service(folder);scenario=demo_scenario();scenario['inputs']['reserve_l']=10000;saved=service.store.save(scenario)
 engine=WorkflowEngine(service,start_worker=False);definition=copy.deepcopy(templates()[0]['definition']);definition.update(active=True,trigger={'type':'interval','interval_seconds':60,'inputs':{'assessment_id':saved['assessment_id']}})
 created=engine.create(definition);engine.publish(created['id'])
 with engine._db()as db:db.execute('UPDATE workflow_versions SET next_due=0 WHERE workflow_id=?',(created['id'],))
 engine.close()
 bootstrap = "import socket,runpy; socket.socket.connect=lambda *_a,**_k: (_ for _ in ()).throw(AssertionError('Network forbidden in worker subprocess')); runpy.run_module('corridor_lifeline.workflow_worker',run_name='__main__')"
 command=[sys.executable,'-c',bootstrap,'--data-dir',tmp,'--once']
 first=subprocess.run(command,cwd=ROOT,env=env,capture_output=True,text=True,timeout=10)
 engine=WorkflowEngine(service,start_worker=False);runs=engine.executions();first_run=runs[0]
 out['scheduled_actual_cli']={'exit_code':first.returncode,'execution_count':len(runs),'status':first_run['status'],'persisted_node_states':[n['status']for n in first_run['nodes']],'event_types':[e['type']for e in first_run['events']]}
 runid=first_run['id'];approval=engine.approve(runid,{'decision':'approve','reviewer':'Isolated QA only','reason':'Synthetic workflow verification; no action.'});engine.close()
 second=subprocess.run(command,cwd=ROOT,env=env,capture_output=True,text=True,timeout=10)
 engine=WorkflowEngine(service,start_worker=False);final=engine.get_execution(runid);metrics=next(n['output']for n in final['nodes']if n['type']=='analytics.resource_continuity')
 out['approval_restart_continuation']={'exit_code':second.returncode,'same_execution':final['id']==runid,'status':final['status'],'artifacts':len(final['artifacts']),'reserve_hours':metrics['hours_to_reserve'],'physical_hours':metrics['hours_to_physical_depletion'],'interruption_hours':metrics['interruption_hours'],'exposure_aud':metrics['exposure_aud'],'external_actions':final['external_actions']}
 duplicate=engine._enqueue(final['definition'],{'inputs':final['inputs'],'idempotency_key':final['idempotency_key']});engine.run_pending()
 out['duplicate_delivery']={'same_execution':duplicate==runid,'execution_count':len(engine.executions()),'artifact_count':len(engine.get_execution(runid)['artifacts'])}
 try:engine.create(dict(templates()[0]['definition'],organisation_id='other-customer'))
 except ValueError:out['foreign_organization_definition_rejected']=True
 else:out['foreign_organization_definition_rejected']=False
 # Recovery from an expired deterministic claim in another queued execution.
 pending=engine.execute(created['id'],{'inputs':{'assessment_id':saved['assessment_id']},'idempotency_key':'recovery-fixture'})
 with engine._db()as db:
  node=copy.deepcopy(pending['nodes'][0]);node.update(status='RUNNING',attempt=1)
  db.execute("UPDATE workflow_node_executions SET status='RUNNING',owner='expired-worker',lease_until=0,payload=? WHERE execution_id=?AND node_id=?",(json.dumps(node),pending['id'],node['node_id']))
 engine.run_pending();recovered=engine.get_execution(pending['id']);out['expired_claim_recovery']={'status':recovered['status'],'recovery_events':sum(e['type']=='node.recovered'for e in recovered['events']),'recovered_first_attempt_count':recovered['nodes'][0]['attempt']}
 engine.close()
 out['passed']=(first.returncode==second.returncode==0 and first_run['status']=='WAITING_FOR_APPROVAL'and final['status']=='COMPLETED'and len(final['artifacts'])==1 and metrics['hours_to_reserve']==34.4 and metrics['hours_to_physical_depletion']==38.4 and metrics['exposure_aud']==240000 and duplicate==runid and out['foreign_organization_definition_rejected']and out['expired_claim_recovery']['recovery_events']==1)
Path('artifacts/workflow-build/review/headless-workflow-results.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out,indent=2));sys.exit(not out['passed'])
