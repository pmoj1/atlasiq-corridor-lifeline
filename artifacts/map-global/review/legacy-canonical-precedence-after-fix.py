"""Isolated source-revision/freshness precedence regression; no provider calls."""
import json,socket,sys,tempfile
from pathlib import Path
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.global_intelligence import GlobalIntelligence,parse_events
from corridor_lifeline.geospatial import features
now=datetime.now(timezone.utc);stamp=int(now.timestamp()*1000)
payload={'type':'FeatureCollection','metadata':{'generated':stamp},'features':[{'type':'Feature','id':'same-quake','geometry':{'type':'Point','coordinates':[140,-21,5]},'properties':{'time':stamp-3600000,'updated':stamp,'mag':4,'place':'Revised provider fixture','url':'https://earthquake.usgs.gov/earthquakes/eventpage/same-quake'}}]}
with tempfile.TemporaryDirectory()as tmp,patch.object(socket.socket,'connect',side_effect=AssertionError('No network')):
 service=MiningService(tmp)
 try:
  service.source_state={'status':'ok','fetched_at':(now-timedelta(days=2)).isoformat(),'evidence':[{'id':'same-quake','title':'Older provider fixture','lat':-20,'lon':130,'observed_at':(now-timedelta(hours=1)).isoformat(),'retrieved_at':(now-timedelta(days=2)).isoformat(),'max_age_hours':168,'url':'https://earthquake.usgs.gov/earthquakes/eventpage/same-quake'}]}
  cache=GlobalIntelligence(Path(tmp)/'global.json',clock=lambda:now);cache.state['events']=parse_events(payload,now);cache.state['events']['error']='Injected latest refresh failure'
  service._global_intelligence=cache
  data=features(service);events=[f for f in data['features']if f['properties']['layer']=='events'];layer=next(l for l in data['layers']if l['id']=='events')
  out={'scope':'Injected oldlegacy and revisedglobal records ofsameproviderID, no livefetch','layer_status':layer['status'],'returned_event':events[0],'expected_coordinates':[140,-21],'expected_status':'stale','passed':len(events)==1 and events[0]['geometry']['coordinates']==[140,-21]and events[0]['properties']['status']=='stale'}
 finally:service.close()
Path('artifacts/map-global/review/legacy-canonical-precedence-after-fix.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out,indent=2))
