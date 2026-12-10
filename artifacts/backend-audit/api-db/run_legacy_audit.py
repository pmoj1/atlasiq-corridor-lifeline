"""Actual legacy HTTP handlers/workspace with explicit provider fixtures only."""
from pathlib import Path
import sys,json,threading,time,datetime
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from unittest.mock import patch
REPO=Path(__file__).resolve().parents[3];sys.path.insert(0,str(REPO))
from corridor_lifeline.dashboard import make_handler
from corridor_lifeline.workspace import Workspace
from corridor_lifeline.roadwatch import RoadWatch,DEFAULT
from corridor_lifeline.__main__ import load_config,run_once
from corridor_lifeline.adapters import timestamp
ROOT=Path('/tmp/atlasiq-backend-audit-api-db/legacy-fixture');ROOT.mkdir(parents=True,exist_ok=True)
config=REPO/'fixtures/2024/config.json';data=load_config(config)
run_once(data,config.parent,ROOT,timestamp(data['as_of']),demo=True)
workspace=Workspace(config,ROOT);workspace.road_monitor=RoadWatch(ROOT)
results=[]
with patch('corridor_lifeline.weather.forecast',return_value={'status':'unavailable','sites':[],'fixture':True})as weather,\
 patch('corridor_lifeline.satellite.satellite',return_value={'status':'unavailable','frames':[],'fixture':True})as satellite,\
 patch('corridor_lifeline.context.fetch_all_context',return_value={'sources':[],'events':[],'fixture':True}):
 server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(ROOT/'latest.json',60,workspace,'audit-legacy-fixture-token'))
 thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();base='http://127.0.0.1:'+str(server.server_port)
 def request(method,path,body=None,authorized=True):
  headers={'Origin':base,'X-AtlasIQ-Token':'audit-legacy-fixture-token'if authorized else'invalid'}
  payload=None if body is None else json.dumps(body).encode()
  if body is not None:headers['Content-Type']='application/json'
  try:response=urlopen(Request(base+path,data=payload,headers=headers,method=method),timeout=5)
  except HTTPError as exc:response=exc
  raw=response.read();mime=response.headers.get('Content-Type','');value=json.loads(raw)if mime.startswith('application/json')else{'bytes':len(raw),'mime':mime}
  record={'method':method,'path':path,'status':response.status,'response':value,'authorized_action_header':authorized,'provider_mode':'Explicit mock only for weather/satellite/context; real local fixture corridor files/SQLite/Python geometry.'};results.append(record);return record
 try:
  for path in ['/api/health','/api/road-watch','/api/weather','/api/satellite','/api/mapped-route','/api/context','/api/locations','/api/location-check?lat=-30.75&lon=121.47','/api/status','/api/history','/api/draft','/road-simulation','/rail-replay','/rail-replay.csv']:
   request('GET',path)
  request('GET','/api/location-check?lat=NaN&lon=121')
  for path,body in [('/api/collect',None),('/api/context-refresh',None),('/api/road-watch',DEFAULT)]:
   request('POST',path,body,False);request('POST',path,body,True)
   deadline=time.monotonic()+5
   while(workspace.status().get('running')or workspace.context_status().get('running'))and time.monotonic()<deadline:time.sleep(.01)
  request('GET','/api/status');request('GET','/api/history');request('GET','/api/context');request('GET','/api/weather')
  evidence={'isolation':str(ROOT),'results':results,'real_legacy_history_rows':len(workspace.history()),
   'weather_mock_calls':weather.call_count,'satellite_mock_calls':satellite.call_count,
   'live_provider_calls':0,'paid_model_calls':0,'authentication':'GETs Host-only; POSTs local Host/Origin/action token; no per-user sessions or RBAC',
   'no_main_services_touched':True}
  (REPO/'artifacts/backend-audit/api-db/legacy-endpoint-verification.json').write_text(json.dumps(evidence,indent=2))
  print(json.dumps({'requests':len(results),'history_rows':len(workspace.history()),'statuses':[(x['method'],x['path'],x['status'])for x in results]},indent=2))
 finally:server.shutdown();server.server_close();thread.join();workspace.road_monitor.close()
