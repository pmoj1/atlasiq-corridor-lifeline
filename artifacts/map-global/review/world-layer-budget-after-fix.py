"""Global viewport cap with >500 catalogue points and cached Australian frames."""
import json,socket,sys,tempfile
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.global_intelligence import parse_events
from corridor_lifeline.mining_monitor import AUSTRALIA_SITES
from corridor_lifeline.geospatial import features
now=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0);stamp=int(now.timestamp()*1000)
payload={'type':'FeatureCollection','metadata':{'generated':stamp},'features':[{'type':'Feature','id':'quake'+str(i),'geometry':{'type':'Point','coordinates':[130,-20,5]},'properties':{'time':stamp-1000,'updated':stamp,'mag':3,'place':'Injected catalogue fixture','url':'https://earthquake.usgs.gov/earthquakes/eventpage/fixture'}}for i in range(600)]}
with tempfile.TemporaryDirectory()as tmp,patch.object(socket.socket,'connect',side_effect=AssertionError('No network')):
 service=MiningService(tmp)
 try:
  cache=service.global_intelligence;cache.state['events']=parse_events(payload,now);cache.state['australia']={'status':'ok','fetched_at':now.isoformat(),'model_run_at':None,'sites':[dict(site,hours=[{'time':now.isoformat(),'rain_mm':0,'temp_c':25,'wind_kmh':10}])for site in AUSTRALIA_SITES]}
  data=features(service,limit=500,at=now.isoformat());weather=next(l for l in data['layers']if l['id']=='weather');out={'scope':'600distinct injectedUSGS-format points+17cachedforecastfixturepoints; no actualprovider','returned':len(data['features']),'truncated':data['meta']['truncated'],'weather_layer':weather,'passed':weather['count']==17}
 finally:service.close()
Path('artifacts/map-global/review/world-layer-budget-after-fix.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps({'returned':out['returned'],'weather_count':weather['count'],'weather_total':weather['total_count'],'passed':out['passed']}))
