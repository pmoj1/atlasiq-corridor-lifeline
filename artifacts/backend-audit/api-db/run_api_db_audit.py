"""Isolated HTTP/SQLite audit. No credential load, paid call or live provider fetch.

All writes are restricted to this artifact directory or the named /tmp audit root.
"""
from pathlib import Path
import sys,os,json,re,ast,sqlite3,threading,time,copy,hashlib,datetime,subprocess,importlib.util
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from unittest.mock import patch
from http.server import ThreadingHTTPServer
REPO=Path(__file__).resolve().parents[3];sys.path.insert(0,str(REPO))
OUT=REPO/'artifacts/backend-audit/api-db';TMP=Path('/tmp/atlasiq-backend-audit-api-db');TMP.mkdir(parents=True,exist_ok=True)
from corridor_lifeline.mining_server import MiningService,Store
from corridor_lifeline.api_v1 import create_app
from corridor_lifeline.mining import demo_scenario,calculate_continuity
from corridor_lifeline.mining_admin import copy_database
from fastapi.testclient import TestClient
NOW=datetime.datetime.now(datetime.timezone.utc).isoformat(); requests=[];checks=[];blocked=[]
def write(name,value): (OUT/name).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n')
def check(name,passed,**evidence): checks.append({'name':name,'passed':bool(passed),**evidence})
def schema(path):
 db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
 tables={}
 for row in db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name"):
  name=row['name'];tables[name]={'sql':row['sql'],'columns':[dict(x)for x in db.execute('PRAGMA table_info('+name+')')],
   'foreign_keys':[dict(x)for x in db.execute('PRAGMA foreign_key_list('+name+')')],
   'indexes':[dict(x)for x in db.execute('PRAGMA index_list('+name+')')],
   'row_count':db.execute('SELECT count(*) FROM '+name).fetchone()[0]}
 result={'database':str(path),'sqlite_version':sqlite3.sqlite_version,'mode':'read-only','integrity':db.execute('PRAGMA integrity_check').fetchone()[0],
  'foreign_keys_connection_setting':db.execute('PRAGMA foreign_keys').fetchone()[0],
  'foreign_key_check':[dict(x)for x in db.execute('PRAGMA foreign_key_check')],
  'user_version':db.execute('PRAGMA user_version').fetchone()[0],'application_id':db.execute('PRAGMA application_id').fetchone()[0],
  'journal_mode':db.execute('PRAGMA journal_mode').fetchone()[0],'tables':tables}
 db.close();return result
class Server:
 def __init__(self,data):
  self.service=MiningService(data,'audit-fixture-access-token-no-real-user')
  self.http=ThreadingHTTPServer(('127.0.0.1',0),self.service.handler());self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
  self.base='http://127.0.0.1:'+str(self.http.server_port);self.cookie=''
 def request(self,method,path,body=None,auth=True,headers=None,raw=None,label=None):
  hdr={'Origin':self.base,'X-AtlasIQ-Token':self.service.csrf}
  if auth:hdr['Cookie']=self.cookie
  if body is not None or raw is not None:hdr['Content-Type']='application/json'
  hdr.update(headers or {});data=raw if raw is not None else json.dumps(body).encode()if body is not None else None
  start=time.perf_counter()
  try: response=urlopen(Request(self.base+path,data=data,headers=hdr,method=method),timeout=6)
  except HTTPError as exc:response=exc
  content=response.read();kind=response.headers.get('Content-Type','');value=json.loads(content)if kind.startswith('application/json')else{'non_json_bytes':len(content),'mime':kind}
  entry={'method':method,'path':path,'label':label,'status':response.status,'elapsed_ms':round((time.perf_counter()-start)*1000,3),
   'response':value,'response_bytes':len(content),'auth_cookie_supplied':bool(auth and self.cookie),
   'headers':{k:v for k,v in response.headers.items()if k.lower()not in('set-cookie',)}}
  if response.headers.get('Set-Cookie'):
   self.cookie=response.headers['Set-Cookie'].split(';')[0]
   entry['session_cookie_attributes']=response.headers['Set-Cookie'].split(';')[1:]
  requests.append(entry);return entry
 def login(self):return self.request('POST','/api/login',{'token':'audit-fixture-access-token-no-real-user'},auth=False,label='isolated fixture sign-in')
 def close(self):self.http.shutdown();self.http.server_close();self.thread.join();self.service.close()

def blocked_call(boundary):
 def fn(*args,**kwargs):blocked.append(boundary);raise OSError('Audit external boundary blocked')
 return fn
fixture_context={'sources':[{'name':'AUDIT FIXTURE, not a live provider','url':'https://example.invalid/audit-earthquake-feed','generated_at':NOW,'fetched_at':NOW,'status':'ok'}],
 'events':[{'id':'audit-event','title':'AUDIT FIXTURE event','url':'https://example.invalid/audit-event','observed_at':NOW,'lat':7.2,'lon':-5.6,'magnitude':3}],
 'limitations':['Injected source fixture only; no actual provider contact or mine impact.']}
# Read only main schema and use the actual SQLite backup API to a NEW target.
main=Path('/Users/a111/.codex/app-data/atlasiq/mining.sqlite3');write('main-schema.json',schema(main))
backup=TMP/'main-readonly-backup.sqlite3';restored=TMP/'main-restored.sqlite3'
backup_report=copy_database(main,backup);restore_report=copy_database(backup,restored)
write('main-backup-restore.json',{'source_open_mode':'read-only','backup':backup_report,'restore':restore_report,'restored_schema':schema(restored)})
with patch.dict(os.environ,{'OPENAI_API_KEY':'','OPENAI_MODEL':''}),\
 patch('corridor_lifeline.mining_ai._request',side_effect=blocked_call('OpenAI')),\
 patch('corridor_lifeline.mining_monitor.fetch_weather',side_effect=blocked_call('weather')),\
 patch('corridor_lifeline.context.fetch_context',return_value=fixture_context)as context_mock,\
 patch('corridor_lifeline.mining_legacy._open_health',side_effect=blocked_call('legacy health probe')):
 server=Server(TMP/'http-fixture');service=server.service
 try:
  check('isolated server starts',server.request('GET','/api/health',auth=False)['status']==200)
  server.login()
  first=server.request('GET','/api/mining/demo')['response'];aid=first['assessment_id'];incident=service.domain.network()['incidents'][0];iid=incident['id']
  now=NOW;run_id='audit-fixture-run-no-model-called'
  service.live_agents._save_run({'id':run_id,'fingerprint':'audit-fixture','status':'completed','started_at':now,'finished_at':now,
   'snapshot':{'as_of':now,'mode':'explicit-offline-fixture','weather_context':{'status':'not_checked','weather':None},'source_context':{'evidence':[]}},
   'result':{'status':'completed','narrative':'AUDIT FIXTURE, no model called.','agents':[],'model_calls':[]},'fixture':True})
  job=server.request('POST','/api/v1/investigations',{'assessment_id':aid,'use_ai':False,'refresh_sources':False})['response'];jid=job['id'];service.jobs.executor.submit(lambda:None).result(timeout=5)
  app=create_app(service);openapi=server.request('GET','/api/v1/openapi.json')['response'];write('openapi-observed.json',openapi)
  typed=[]
  for route in app.routes:
   if hasattr(route,'methods'):
    for method in sorted(route.methods):
     if method not in('GET','POST'):continue
     typed.append({'method':method,'path':route.path,'name':route.name,'request_schema':bool(getattr(route,'body_field',None)),
      'response_schema':bool(getattr(route,'response_model',None)),'source':'corridor_lifeline/api_v1.py'})
  replacements={'{job_id}':jid,'{incident_id}':iid,'{run_id}':run_id}
  compat_get=['/api/mining/demo','/api/mining/jobs','/api/mining/jobs/{job_id}','/api/mining/monitor','/api/mining/history','/api/mining/ai/connection','/api/mining/live-agents','/api/mining/network','/api/mining/assessments/{assessment_id}']
  post_bodies={
   '/api/v1/continuity/scenarios':{'inputs':demo_scenario()['inputs'],'options':demo_scenario()['options']},
   '/api/v1/continuity/sensitivity':{'assessment_id':aid},
   '/api/v1/investigations':{'assessment_id':aid,'use_ai':False,'refresh_sources':False},
   '/api/v1/incidents/{incident_id}/transitions':{'state':'acknowledged','expected_version':1,'actor':'AUDIT fixture','reason':'Isolated state transition only'},
   '/api/mining/ai/connection':{'key':'invalid-fixture-not-a-key','model':'not-valid!'},
   '/api/mining/live-agents':{'enabled':False,'max_runs_per_day':1},
   '/api/mining/jobs':{'assessment_id':aid,'use_ai':False,'refresh_sources':False},
   '/api/mining/monitor':{'enabled':False},
   '/api/mining/calculate':{'inputs':demo_scenario()['inputs'],'options':demo_scenario()['options']},
   '/api/mining/incidents/{incident_id}/transition':{'state':'investigating','expected_version':2,'actor':'AUDIT fixture','reason':'Isolated compatibility transition'},
   '/api/mining/approval':{'assessment_id':aid,'option_id':'alternative','decision':'approved','reviewer':'AUDIT fixture','reason':'Synthetic test only, no operational action'},
   '/api/mining/sources':{},
   '/api/mining/investigate':{'assessment_id':aid,'use_ai':False}}
  replacements['{assessment_id}']=aid
  endpoint_results=[]
  for item in typed+[{'method':'GET','path':p,'source':'corridor_lifeline/mining_server.py','surface':'compatibility'}for p in compat_get]+[{'method':'POST','path':p,'source':'corridor_lifeline/mining_server.py','surface':'compatibility'}for p in post_bodies if not p.startswith('/api/v1/')]:
   template=item['path'];path=template
   for pattern,value in replacements.items():path=path.replace(pattern,value)
   method=item['method'];body=post_bodies.get(template)if method=='POST'else None
   denied=server.request(method,path,body,auth=False,label='per-endpoint unauthenticated gate')
   if method=='POST':
    csrf=server.request(method,path,body,headers={'X-AtlasIQ-Token':'invalid'},label='per-endpoint CSRF gate')
   else:csrf=None
   result=server.request(method,path,body,label='authenticated endpoint verification')
   endpoint_results.append({**item,'resolved_path':path,'unauthenticated_status':denied['status'],'csrf_rejected_status':csrf['status']if csrf else None,
    'authenticated_status':result['status'],'response_keys':list(result['response'])if isinstance(result['response'],dict)else None,
    'fixture_scope':'Real HTTP + real isolated SQLite; no external providers/models. Source refresh alone uses an injected source fixture.',
    'note':'Credential-writing path tested only with invalid values; no private file accessed.'if template=='/api/mining/ai/connection'and method=='POST'else None})
   if method=='POST'and template in('/api/v1/investigations','/api/mining/jobs'):service.jobs.executor.submit(lambda:None).result(timeout=5)
  check('all protected endpoint auth gates',all(row['unauthenticated_status']==401 for row in endpoint_results),results=[{'path':r['path'],'status':r['unauthenticated_status']}for r in endpoint_results if r['unauthenticated_status']!=401])
  check('all protected POSTs reject missing/invalid CSRF',all(row['csrf_rejected_status']==403 for row in endpoint_results if row['method']=='POST'))
  check('direct ASGI bypass denied',TestClient(app).get('/api/v1/sites').status_code==403)
  check('host allowlist rejects attacker host',server.request('GET','/api/v1/sites',headers={'Host':'attacker.invalid'})['status']==403)
  check('cross-origin write rejected',server.request('POST','/api/mining/approval',post_bodies['/api/mining/approval'],headers={'Origin':'https://attacker.invalid'})['status']==403)
  # Required arithmetic through real HTTP/persistence, not independent replacement maths.
  required=demo_scenario();required['inputs']['reserve_l']=10000
  saved=server.request('POST','/api/v1/continuity/scenarios',{'inputs':required['inputs'],'options':required['options']})['response'];base=saved['comparison']['baseline'];alternate=next(o for o in saved['comparison']['options']if o['id']=='alternative')
  check('mandatory backend arithmetic',abs(base['hours_to_reserve']-34.4)<1e-10 and abs(base['hours_to_physical_depletion']-38.4)<1e-10 and abs(base['interruption_hours']-9.6)<1e-10 and base['exposure_aud']==240000 and alternate['net_benefit_aud']==205000,assessment_id=saved['assessment_id'],baseline=base,alternative=alternate)
  for name,updates,expected in [('zero_burn',{'consumption_lph':0},201),('missing_consumption',{'consumption_lph':None},422),('negative_inventory',{'fuel_l':-1},422),('already_below_reserve',{'reserve_l':100000},201),('nan',{'fuel_l':float('nan')},400)]:
   body={'inputs':dict(required['inputs'],**updates),'options':[]};value=server.request('POST','/api/v1/continuity/scenarios',body,label=name)
   check('edge '+name,value['status']==expected,status=value['status'])
  bad_units={'inputs':dict(required['inputs'],unit='gallons',currency='USD'),'options':[]}
  typed_units=server.request('POST','/api/v1/continuity/scenarios',bad_units,label='unsupported units typed')
  compat_units=server.request('POST','/api/mining/calculate',bad_units,label='unsupported units compatibility')
  check('compatibility rejects unsupported unit metadata',compat_units['status']>=400,typed_status=typed_units['status'],compatibility_status=compat_units['status'])
  # Duplicate approval retry / cross-assessment and missing ID validation.
  body=post_bodies['/api/mining/approval'];d1=server.request('POST','/api/mining/approval',body)['response'];d2=server.request('POST','/api/mining/approval',body)['response']
  check('approval retry idempotency',d1['id']==d2['id'],first_id=d1['id'],second_id=d2['id'],note='Same request produces independent decisions; no idempotency key supported.')
  other=demo_scenario();other['options']=[{'id':'other-only','cost_aud':0}]
  other_id=service.store.save(other)['assessment_id'];cross=server.request('POST','/api/mining/approval',dict(body,assessment_id=other_id))
  check('approval cannot borrow foreign assessment option',cross['status']==400,status=cross['status'])
  injection=server.request('GET',"/api/mining/assessments/not-found%27%20OR%201=1--")
  check('assessment ID prepared-query boundary',injection['status']==404,status=injection['status'])
  for domain in ('organisations','users','workspaces','notifications','workflows','shipments','suppliers','resources','intelligence/events','geo/exposures'):
   missing=server.request('POST'if domain=='organisations'else'GET','/api/v1/'+domain,{'name':'Audit organisation A'}if domain=='organisations'else None,label='requested domain availability')
   checks.append({'name':'domain '+domain,'passed':missing['status']!=404,'status':missing['status'],'classification':'MISSING'if missing['status']==404 else'EXISTS'})
  # Atomic incident update+audit rollback on an injected SQLite constraint failure.
  current=service.domain.network()['incidents'][0];pre=copy.deepcopy(current)
  with service.store.connect()as db:db.execute("CREATE TRIGGER audit_force_failure BEFORE INSERT ON domain_audit BEGIN SELECT RAISE(ABORT,'AUDIT forced rollback');END")
  target={'open':'acknowledged','acknowledged':'investigating','investigating':'review','review':'resolved','resolved':'open'}[current['state']]
  failed=server.request('POST',f'/api/v1/incidents/{iid}/transitions',{'state':target,'expected_version':current['version'],'actor':'AUDIT fixture','reason':'Force rollback in isolated DB'},label='transaction failure')
  after=service.domain.network()['incidents'][0]
  check('incident and audit transaction atomic on failure',after==pre and failed['status']==503,status=failed['status'],unchanged=after==pre)
  with service.store.connect()as db:db.execute('DROP TRIGGER audit_force_failure')
  # Schema constraints are probed inside a rolled-back isolated transaction only.
  with service.store.connect()as db:
   db.execute('BEGIN');accepted=True
   try:db.execute('INSERT INTO approvals VALUES (?,?,?)',('audit-orphan','absent-assessment','{}'))
   except sqlite3.IntegrityError:accepted=False
   db.rollback()
  check('database rejects orphan approval foreign key',not accepted,orphan_insert_accepted=accepted)
  with service.store.connect()as db:
   before_demo=db.execute('SELECT count(*)FROM assessments').fetchone()[0]
  server.request('GET','/api/mining/demo',label='GET side-effect probe')
  with service.store.connect()as db:after_demo=db.execute('SELECT count(*)FROM assessments').fetchone()[0]
  check('GET demo is read-only',before_demo==after_demo,before=before_demo,after=after_demo)
  # Real restart: original SQLite ledger survives, sessions do not.
  counts_before={name:value['row_count']for name,value in schema(service.store.path)['tables'].items()}
  data_path=service.store.path.parent;oldcookie=server.cookie;server.close();server=Server(data_path);service=server.service
  server.cookie=oldcookie;lost_session=server.request('GET','/api/mining/history')['status'];server.login()
  recovered=server.request('GET','/api/mining/assessments/'+saved['assessment_id'])
  network_after=server.request('GET','/api/mining/network')['response'];audit_after=server.request('GET',f'/api/v1/incidents/{iid}/audit')['response']
  check('backend restart preserves assessments/relationships/audit',recovered['status']==200 and recovered['response']['assessment_id']==saved['assessment_id'] and len(network_after['graph']['edges'])==8 and len(audit_after['items'])==2,session_rejected_after_restart=lost_session==401,graph_edges=len(network_after['graph']['edges']),audit_rows=len(audit_after['items']))
  check('restart does not reenable paid agents',not service.live_agents.status()['enabled'])
  iso_schema=schema(service.store.path);write('isolated-schema.json',iso_schema)
  # True backup and restore of the exercised fixture to a NEW destination.
  iso_backup=TMP/'exercise-backup.sqlite3';iso_restore_dir=TMP/'exercise-restored';iso_restore_dir.mkdir(exist_ok=True);iso_restore=iso_restore_dir/'mining.sqlite3'
  rb=copy_database(service.store.path,iso_backup);rr=copy_database(iso_backup,iso_restore)
  original_rows={name:v['row_count']for name,v in iso_schema['tables'].items()}
  restored_schema=schema(iso_restore);restore_server=Server(iso_restore_dir)
  try:
   restore_server.login();restored_record=restore_server.request('GET','/api/mining/assessments/'+saved['assessment_id']);restored_network=restore_server.request('GET','/api/v1/operations/network')['response']
   check('actual backup restore usable via HTTP',restored_record['status']==200 and len(restored_network['graph']['edges'])==8 and original_rows=={name:v['row_count']for name,v in restored_schema['tables'].items()},restored_integrity=restored_schema['integrity'],restored_edges=len(restored_network['graph']['edges']))
  finally:restore_server.close()
  write('isolated-backup-restore.json',{'backup':rb,'restore':rr,'row_counts_before':original_rows,'row_counts_restored':{name:v['row_count']for name,v in restored_schema['tables'].items()}})
  # Wrong-but-valid legacy schema passes backup integrity; readiness only SELECT1.
  bad_dir=TMP/'schema-mismatch';bad_dir.mkdir(exist_ok=True);bad_path=bad_dir/'mining.sqlite3'
  with sqlite3.connect(bad_path)as db:db.execute('CREATE TABLE assessments(id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE,payload TEXT NOT NULL)')
  bad=Server(bad_dir)
  try:
   bad.login();ready=bad.request('GET','/api/v1/health/ready');failed_save=bad.request('POST','/api/v1/continuity/scenarios',{'inputs':required['inputs'],'options':[]})
   check('readiness detects incompatible schema',ready['status']!=200,readiness_status=ready['status'],write_status=failed_save['status'],readiness=ready['response'])
  finally:bad.close()
  write('endpoint-inventory.json',{'typed_and_compatibility':endpoint_results,'login':{'method':'POST','path':'/api/login','verified':True,'session_scope':'single shared-token demonstration workspace, not user/organisation RBAC'},'public':['GET /api/health','GET /','GET /mining','GET fixed asset allowlist'],'openapi_observed':'openapi-observed.json'})
 finally:server.close()
write('http-verification.json',{'isolation':str(TMP),'provider_mode':'credential-free; model/weather blocked; explicit context refresh uses declared fixture','requests':requests,'checks':checks,'external_blocked_calls':blocked,'actual_external_provider_requests':0,'actual_paid_model_calls':0})
print(json.dumps({'checks':len(checks),'passed':sum(c['passed']for c in checks),'nonpasses':[c['name']for c in checks if not c['passed']],'http_requests':len(requests),'artifacts':str(OUT)},indent=2))
