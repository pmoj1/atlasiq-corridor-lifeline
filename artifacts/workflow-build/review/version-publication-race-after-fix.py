"""Isolated publication between trigger snapshot read and enqueue transaction."""
import copy,json,sys,tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from corridor_lifeline.mining_server import Store
from corridor_lifeline.workflow_engine import WorkflowEngine
out=[]
for trigger_type in ('event','interval'):
 with tempfile.TemporaryDirectory()as tmp:
  service=SimpleNamespace(store=Store(Path(tmp)/'state.db'));engine=WorkflowEngine(service,start_worker=False)
  definition={'name':'Publication race fixture','active':True,'nodes':[{'id':'artifact','type':'output.json_artifact'}],'trigger':{'type':trigger_type,**({'event_type':'inventory.updated'}if trigger_type=='event'else{'interval_seconds':60})}}
  first=engine.create(definition);engine.publish(first['id'])
  if trigger_type=='interval':
   with engine._db()as db:db.execute('UPDATE workflow_versions SET next_due=0 WHERE workflow_id=?',(first['id'],))
  enqueue=engine._enqueue;published=[]
  def swap(snapshot,body,*args,**kwargs):
   if not published:
    second=copy.deepcopy(definition);second.update(workflow_id=first['id'],version=2,active=False)
    engine.create(second);engine.publish(first['id']);published.append(True)
   return enqueue(snapshot,body,*args,**kwargs)
  with patch.object(engine,'_enqueue',side_effect=swap):
   fired=engine.trigger({'id':'race-event','type':'inventory.updated'})if trigger_type=='event'else engine.run_due()
  out.append({'trigger_type':trigger_type,'fired':fired,'execution_versions':[r['version']for r in engine.executions()],'expected':'No retired version execution after v2 inactive publication'});engine.close()
Path('artifacts/workflow-build/review/version-publication-race-after-fix.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out,indent=2))
