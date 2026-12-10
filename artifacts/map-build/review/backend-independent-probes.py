"""Actual typed GeoJSON endpoint with isolated records and explicit cached fixtures."""
import copy,json,socket,sys,tempfile
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.api_v1 import create_app,dispatch
from corridor_lifeline.geospatial import in_view
out=[]
with tempfile.TemporaryDirectory()as tmp,patch.object(socket.socket,'connect',side_effect=AssertionError('No network')):
 service=MiningService(tmp);app=create_app(service);network=service.domain.network()
 try:
  # Query a real API route with controlled cached records: no source provider.
  fake={'status':'stale','weather':{'status':'stale','model_run_at':None,'fetched_at':'2020-01-01T00:00:00Z','sites':[{'name':'Illustrative fixture point','lat':7,'lon':-5,'hours':[{'time':'2020-01-01T00:00:00Z','rain_mm':None,'wind_kmh':12,'temp_c':25}]}]}}
  with patch.object(service.monitor,'status',return_value=fake):
   query=urlencode({'at':'2020-01-01T10:30:00+10:00','west':-6,'east':-4,'south':6,'north':8})
   result,status=dispatch(app,'GET','/api/v1/geospatial/features?'+query,{})
   forecast=next(f for f in result['features']if f['properties']['layer']=='weather')
   out.append({'case':'aware offset selects original hourly frame','passed':status==200 and forecast['properties']['valid_at']=='2020-01-01T00:00:00Z','requested_at':result['meta']['at'],'actual_valid_at':forecast['properties']['valid_at']})
   out.append({'case':'missing rain remains null and original fetch retained','passed':forecast['properties']['rain_mm']is None and forecast['properties']['retrieved_at']=='2020-01-01T00:00:00Z'and forecast['properties']['status']=='stale'})
   out.append({'case':'bbox claim is explicitly nonauthoritative','passed':result['meta']['spatial_analysis']=='display_bbox_only_not_postgis'})
  cases=[({'type':'LineString','coordinates':[[170,0],[175,0],[-175,0],[-170,0]]},(169,171,-5,5),True),({'type':'LineString','coordinates':[[170,0],[175,0],[-175,0],[-170,0]]},(-171,-169,-5,5),True),({'type':'LineString','coordinates':[[179,0],[-179,0]]},(-10,10,-5,5),False),({'type':'Point','coordinates':[-180,0]},(170,-170,-5,5),True)]
  for i,(geometry,bbox,expected)in enumerate(cases):out.append({'case':'dateline-'+str(i),'passed':in_view(geometry,*bbox)==expected})
  service.source_state={'status':'ok','evidence':[{'id':'future-fixture','title':'Future date fixture','lat':7,'lon':-5,'observed_at':'2099-01-01T00:00:00Z','max_age_hours':48,'url':'https://earthquake.usgs.gov/'}]}
  result,status=dispatch(app,'GET','/api/v1/geospatial/features',{})
  future=next(f for f in result['features']if f['properties']['layer']=='events')
  out.append({'case':'future-dated source is unknown not current','passed':future['properties']['status']=='unknown'})
  out.append({'case':'unconfigured tracking/hazards remain unavailable','passed':all(not next(l for l in result['layers']if l['id']==key)['available']for key in ['vessels','aircraft','fleet','floods','fires'])})
  out.append({'case':'GET does not initialize or execute live AI','passed':service._live_agents is None})
 finally:service.close()
Path('artifacts/map-build/review/backend-independent-results.json').write_text(json.dumps({'cases':out,'passed':sum(x['passed']for x in out),'total':len(out),'scope':'Isolated SQLite and cached fixture point; no actual external fetch/model or authoritative spatial analysis'},indent=2)+'\n');print(json.dumps({'passed':sum(x['passed']for x in out),'total':len(out),'failures':[x for x in out if not x['passed']]}))
