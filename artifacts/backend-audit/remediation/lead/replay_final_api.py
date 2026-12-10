"""Real isolated HTTP/SQLite replay of implemented subset, not full causal E2E."""
from pathlib import Path
from datetime import datetime,timezone
import json,re,time,secrets,math
from urllib.request import build_opener,ProxyHandler,Request
from corridor_lifeline.mining import demo_scenario
base=Path('artifacts/backend-audit/remediation/browser');origin='http://127.0.0.1:8781'
client=build_opener(ProxyHandler({}))
with client.open(origin,timeout=10) as r:html=r.read().decode()
token=re.search(r'name="atlasiq-token" content="([^"]+)"',html).group(1)
requests=[]
def call(path,body=None):
 headers={'Accept':'application/json'}
 if body is not None:headers.update({'Content-Type':'application/json','Origin':origin,'X-AtlasIQ-Token':token})
 req=Request(origin+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
 with client.open(req,timeout=15) as r:status=r.status;data=json.load(r)
 requests.append({'method':'GET' if body is None else 'POST','path':path,'status':status})
 return data
correlation='backend-audit-'+secrets.token_hex(8)
ready=call('/api/v1/health/ready');scenario=demo_scenario();scenario['inputs']['reserve_l']=10000
assessment=call('/api/v1/continuity/scenarios',{'inputs':scenario['inputs'],'options':scenario['options']});key=assessment['assessment_id']
job=call('/api/v1/investigations',{'assessment_id':key,'use_ai':False,'refresh_sources':False});job_id=job['id']
end=time.monotonic()+15
while job['status'] in ('queued','running') and time.monotonic()<end:
 time.sleep(.05);job=call('/api/v1/jobs/'+job_id)
assert job['status']=='completed',job['status']
assert job['result']['ai']['status']=='not_requested'
network=call('/api/v1/operations/network');incident_id=network['incidents'][0]['id']
detail=call('/api/v1/incidents/'+incident_id)
transitions=[]
for target in ('acknowledged','investigating'):
 if target in detail['allowed_transitions']:
  transition=call('/api/v1/incidents/'+incident_id+'/transitions',{'state':target,'expected_version':detail['incident']['version'],'actor':'Backend compliance QA','reason':correlation+': explicit synthetic review only; no causal mine impact established.'})
  transitions.append(transition);detail=call('/api/v1/incidents/'+incident_id)
decision=call('/api/mining/approval',{'assessment_id':key,'option_id':'alternative','decision':'approved','reviewer':'Backend compliance QA','reason':correlation+': synthetic planning comparison only; no order, dispatch, route change or verified supplier commitment.'})
export=call('/api/mining/assessments/'+key)
(base/'final-assessment.json').write_text(json.dumps(export,indent=2)+'\n')
(base/'final-job.json').write_text(json.dumps(job,indent=2)+'\n')
(base/'final-incident-audit.json').write_text(json.dumps(call('/api/v1/incidents/'+incident_id+'/audit'),indent=2)+'\n')
b=assessment['comparison']['baseline'];assert math.isclose(b['hours_to_reserve'],34.4) and math.isclose(b['hours_to_physical_depletion'],38.4) and b['exposure_aud']==240000
assert decision['execution_status']=='not_executed'
result={'at':datetime.now(timezone.utc).isoformat(),'audit_correlation_id':correlation,'correlation_limit':'Audit-level ID in QA reasons/evidence; product has assessment/job links but no unified source-event correlation/outbox.','scope':'Actual isolated HTTP, copied real SQLite/forecast snapshots, synthetic operations. No fresh source or model requests; no automatic weather-to-incident causality.','readiness':ready,'assessment_id':key,'job_id':job_id,'job_status':job['status'],'tool_event_count':len(job['events']),'ai_status':job['result']['ai']['status'],'reserve_hours':b['hours_to_reserve'],'physical_depletion_hours':b['hours_to_physical_depletion'],'exposure_aud':b['exposure_aud'],'decision_id':decision['id'],'decision_execution_status':decision['execution_status'],'incident_transitions':[t['incident']['state'] for t in transitions],'forecast_points':len((job['result']['investigation'].get('weather_context') or {}).get('weather',{}).get('sites',[])),'requests':requests,'full_backend_chain_first_failure':3}
(base/'final-api-replay.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps({k:v for k,v in result.items() if k not in ('readiness','requests')},indent=2))
