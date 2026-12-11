"""Isolated persistent public-cache/viewport semantics; fixtures, no provider calls."""
import copy,json,socket,sys,tempfile
from datetime import datetime,timezone,timedelta
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.global_intelligence import GlobalIntelligence,parse_events
from corridor_lifeline.mining_monitor import AUSTRALIA_SITES
from corridor_lifeline.geospatial import features
now=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0);clock=[now];calls={'events':0,'weather':0};checks=[]
def events():
 calls['events']+=1;stamp=int(now.timestamp()*1000)
 return parse_events({'type':'FeatureCollection','metadata':{'generated':stamp},'features':[{'type':'Feature','id':'au-fixture','geometry':{'type':'Point','coordinates':[130,-20,5]},'properties':{'time':stamp-1000,'updated':stamp,'mag':3,'place':'Injected USGS-format fixture','url':'https://earthquake.usgs.gov/earthquakes/eventpage/fixture'}}]},now)
def weather():
 calls['weather']+=1
 return {'status':'partial','model':'Injected model-format fixture','model_run_at':None,'fetched_at':now.isoformat(),'source_url':'https://open-meteo.com/en/docs/ecmwf-api','sites':[dict(site,hours=[{'time':(now+timedelta(hours=i)).isoformat(),'rain_mm':None if i==0 else 0,'temp_c':25,'wind_kmh':10}for i in range(48)])for site in AUSTRALIA_SITES]}
def wait(cache):
 with cache.condition:assert cache.condition.wait_for(lambda:not cache.checking,timeout=3)
with tempfile.TemporaryDirectory()as tmp,patch.object(socket.socket,'connect',side_effect=AssertionError('No network')):
 path=Path(tmp)/'global-intelligence.json';cache=GlobalIntelligence(path,events,weather,lambda:clock[0]);service=MiningService(tmp);service._global_intelligence=cache
 try:
  for _ in range(3):cache.status()
  checks.append({'case':'constructor/status never fetch','passed':calls=={'events':0,'weather':0}})
  cache.refresh();wait(cache);snapshot=cache.status()
  data=features(service,west=112,east=154,south=-44,north=-10,at=now.isoformat());w=[f for f in data['features']if f['properties']['layer']=='weather']
  checks.append({'case':'17 actual cached fixture points rendered for Australia without synthetic mine relabeling','passed':len(w)==17 and all(f['properties']['simulated']is False and f['properties']['region']=='Australia'for f in w)})
  checks.append({'case':'missing rain/model-run preserved explicitly','passed':all(f['properties']['rain_mm']is None and f['properties']['model_run_at']is None for f in w)})
  empty=features(service,west=-40,east=-30,south=0,north=10,at=now.isoformat());layers={l['id']:l for l in empty['layers']}
  checks.append({'case':'empty viewport does not disable configured available sources','passed':not empty['features']and layers['events']['configured']and layers['events']['available']and layers['events']['count']==0 and layers['weather']['configured']and layers['weather']['available']})
  checks.append({'case':'unconfigured tracking/hazards remain unavailable','passed':all(not layers[k]['configured']and not layers[k]['available']for k in ('vessels','aircraft','fleet','floods','fires'))})
  before=calls.copy();cache.close();restored=GlobalIntelligence(path,events,weather,lambda:clock[0]);service._global_intelligence=restored
  checks.append({'case':'restart retains17points and original timestamps without network or auto-enable','passed':len(restored.status()['australia']['sites'])==17 and restored.status()['australia']['fetched_at']==snapshot['australia']['fetched_at']and not restored.status()['enabled']and calls==before})
  clock[0]=now+timedelta(hours=2);aged=restored.status()
  checks.append({'case':'read-time source aging marks stale without refetch/timestamp upgrade','passed':aged['events']['status']=='stale'and aged['australia']['status']=='stale'and aged['events']['fetched_at']==snapshot['events']['fetched_at']and calls==before})
  def fail():raise OSError('private failure fixture')
  restored.fetch_events_fn=restored.fetch_australia_fn=fail;restored.refresh();wait(restored);failed=restored.status()
  checks.append({'case':'failed refresh retains records/times and exposes sanitized error','passed':len(failed['australia']['sites'])==17 and failed['events']['features']and failed['events']['fetched_at']==snapshot['events']['fetched_at']and failed['events']['error']and'private failure fixture'not in json.dumps(failed)})
 finally:service.close()
out={'checks':checks,'passed':sum(bool(x['passed'])for x in checks),'total':len(checks),'scope':'Actual temporary cache/thread/GeoJSON with USGS-format and17-point model fixtures; no fresh real provider verification.'}
Path('artifacts/map-global/review/sources-independent-results.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps({'passed':out['passed'],'total':out['total'],'failures':[x for x in checks if not x['passed']]}));sys.exit(out['passed']!=out['total'])
