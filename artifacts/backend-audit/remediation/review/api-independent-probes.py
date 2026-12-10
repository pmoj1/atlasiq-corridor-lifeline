"""Read-only product review; adversarial state only in isolated temporary ledgers."""
import copy,hashlib,json,os,socket,sqlite3,sys,tempfile
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[4];sys.path.insert(0,str(ROOT))
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.mining_schema import ledger_schema_status
from corridor_lifeline.api_v1 import create_app,dispatch
from corridor_lifeline.mining import demo_scenario,calculate_continuity,compare_contingencies
out=[]
with patch.object(socket.socket,'connect',side_effect=AssertionError('No network permitted')):
 for kind in ('uri_characters','missing_file','view_substitution','reordered_columns','optional_ai_incompatible'):
  with tempfile.TemporaryDirectory() as tmp:
   folder=Path(tmp)/'spaces ? # café';service=MiningService(folder);path=service.store.path
   try:
    expected=200
    if kind=='missing_file':path.unlink();expected=503
    elif kind=='view_substitution':
     with service.store.connect()as db:db.execute('DROP TABLE approvals');db.execute('CREATE VIEW approvals AS SELECT 1 AS id,2 AS assessment_id,3 AS payload')
     expected=503
    elif kind=='reordered_columns':
     with service.store.connect()as db:db.execute('DROP TABLE approvals');db.execute('CREATE TABLE approvals (payload TEXT NOT NULL,assessment_id TEXT NOT NULL,id TEXT PRIMARY KEY)')
     expected=503
    elif kind=='optional_ai_incompatible':
     with service.store.connect()as db:db.execute('CREATE TABLE live_agent_runs (wrong INTEGER)')
    before=hashlib.sha256(path.read_bytes()).hexdigest()if path.exists()else None
    result,status=dispatch(create_app(service),'GET','/api/v1/health/ready',{})
    after=hashlib.sha256(path.read_bytes()).hexdigest()if path.exists()else None
    out.append({'case':kind,'status':status,'expected':expected,'unchanged':before==after,'passed':status==expected and before==after,'note':'Optional AI excluded deliberately; this is not AI-readiness proof.'if kind=='optional_ai_incompatible'else''})
   finally:service.close()
 # Direct engine and typed route nested/case variants must reject, preserve state.
 for location in ('uppercase_currency','nested_option_delivery','nested_option_burn'):
  with tempfile.TemporaryDirectory()as tmp:
   service=MiningService(tmp);scenario=demo_scenario()
   if location=='uppercase_currency':scenario['inputs']['CURRENCY']='USD'
   elif location=='nested_option_delivery':scenario['options'][0]['overrides']={'deliveries':[{'hours':1,'quantity_l':1,'confirmed':True,'quantity_UNITS':'gallons'}]}
   else:scenario['options'][0]['overrides']={'burn_schedule':[{'hours':1,'consumption_lph':1,'currency_code':'USD'}]}
   direct=False
   try:compare_contingencies(scenario['inputs'],scenario['options'])
   except ValueError:direct=True
   result,status=dispatch(create_app(service),'POST','/api/v1/continuity/scenarios',{'content-type':'application/json'},json.dumps({'inputs':scenario['inputs'],'options':scenario['options']}).encode())
   with service.store.connect()as db:count=db.execute('SELECT count(*)FROM assessments').fetchone()[0]
   out.append({'case':location,'direct_rejected':direct,'typed_status':status,'saved_assessments':count,'passed':direct and status==422 and count==0});service.close()
Path('artifacts/backend-audit/remediation/review/api-independent-results.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps({'cases':len(out),'passed':sum(r['passed']for r in out),'failures':[r for r in out if not r['passed']]}))
