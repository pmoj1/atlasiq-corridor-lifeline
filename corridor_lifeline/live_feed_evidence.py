"""Bounded, provenance-preserving cached feed projection for model tools.

No network or collector refresh is invoked here. Feature IDs remain the same
canonical IDs used by the map API. Geometry references never become impacts.
"""
import copy
from datetime import datetime
import json
import math
from urllib.parse import urlsplit

MAX_RECORDS=100
MAX_BYTES=160_000
LAYERS={'events','weather','floods','fires','cyclones','roads','aircraft','news'}
PRIORITY={'floods':0,'fires':0,'cyclones':0,'roads':1,'news':2,'events':3,'weather':4,'aircraft':5}
FIELDS=('name','title','source','source_id','source_url','event_url','feed_source_url','observed_at','updated_at',
 'provider_updated_at','retrieved_at','valid_at','fromdate','todate','geometry_date','polygondate','polygonlabel',
 'event_date','event_date_raw','ingested_at','batch_at','batch_stamp','model_run_at','geometry_role','raw_geometry_role',
 'temporal_state','provider_action','provider_status','provider_iscurrent','provider_certainty','alert_level','event_code',
 'location_name','country_code','coverage','notice','date_basis','licence_notice','status','retrieval_health',
 'rain_mm','wind_kmh','temp_c','magnitude','callsign','registration','altitude_baro_ft','ground_speed_knots','track_degrees','coordinate_basis','closure_type','ClosureTyp')

def stamp(value):
 try:
  result=datetime.fromisoformat(value.replace('Z','+00:00'));return result if result.tzinfo else None
 except (TypeError,ValueError,AttributeError):return None

def scalar(value,limit=500):
 if value is None or type(value) is bool:return value
 if type(value) in (int,float):return value if math.isfinite(value) else None
 return value[:limit] if isinstance(value,str) else None

def url(value):
 if not isinstance(value,str) or len(value)>2000 or any(ord(c)<32 for c in value):return None
 try:
  p=urlsplit(value)
  return value if p.scheme in ('http','https') and p.hostname and not p.username and not p.password else None
 except ValueError:return None

def compact(feature,public=False):
 if not isinstance(feature,dict) or not isinstance(feature.get('properties'),dict):return None
 p=feature['properties'];key=feature.get('id');layer=p.get('layer')
 if not isinstance(key,str) or not 1<=len(key)<=200 or layer not in LAYERS or p.get('simulated') is True or public and p.get('source_id')=='vic':return None
 result={'id':key,'layer':layer,'simulated':False}
 for field in FIELDS:
  if field in p:result[field]=url(p[field]) if field.endswith('_url') else scalar(p[field])
 geometry=feature.get('geometry',{});result['geometry']={'type':scalar(geometry.get('type'))}
 coords=geometry.get('coordinates')
 if geometry.get('type')=='Point' and isinstance(coords,list) and len(coords)>=2 and all(type(v) in (int,float) and math.isfinite(v) for v in coords[:2]) and -180<=coords[0]<=180 and -90<=coords[1]<=90:
  result['geometry']['coordinates']=coords[:2]
 bounds=feature.get('bbox')
 if isinstance(bounds,list) and len(bounds) in (4,6) and all(type(v) in (int,float) and math.isfinite(v) for v in bounds):result['geometry']['bbox']=bounds
 for field in ('categories','references'):
  if isinstance(p.get(field),list):
   result[field]=[{k:(url(v) if k=='url' else scalar(v,160)) for k,v in item.items() if k in ('id','title','url')} for item in p[field][:4] if isinstance(item,dict)]
 # Keep critical fields if exceptionally verbose provider descriptions overflow.
 if len(json.dumps(result,allow_nan=False).encode())>6000:
  for field in ('notice','coverage','licence_notice','date_basis','title'):result.pop(field,None)
 return result

def build_feed_context(service,weather_context,source_context,now,record_id=None):
 if record_id is not None and (not isinstance(record_id,str) or not record_id.strip() or len(record_id)>200):raise ValueError('record_id must be a canonical cached feature ID')
 public=bool(getattr(service,'public_origin',''));records=[];receipts=[];gaps=[]
 def receipt(name,snapshot):
  sources=snapshot.get('sources')
  if not isinstance(sources,list):sources=[dict(snapshot,id=name)]
  for item in sources:
   if not isinstance(item,dict):continue
   key=item.get('id') or item.get('source_id') or name
   if public and key=='vic':
    receipts.append({'id':'vic','status':'restricted','gaps':['VIC source excluded from public-origin model context pending redistribution rights.']});continue
   value={k:scalar(item[k],500) for k in ('id','source_id','source','source_url','status','error','coverage','retrieved_at','fetched_at','generated_at','batch_at') if k in item}
   value.setdefault('id',str(key));value.setdefault('status',snapshot.get('status','unknown'))
   value['gaps']=[scalar(g,300) for g in item.get('gaps',[])[:5] if isinstance(g,str)] if isinstance(item.get('gaps',[]),list) else ['Malformed provider gaps']
   receipts.append(value)
 def features(values):
  if isinstance(values,list):
   for value in values:
    item=compact(value,public)
    if item:records.append(item)
 def forecasts(data,status,prefix):
  if not isinstance(data,dict):return
  for i,site in enumerate(data.get('sites',[]) if isinstance(data.get('sites',[]),list) else []):
   if not isinstance(site,dict):continue
   hour=next((h for h in site.get('hours',[]) if isinstance(h,dict) and (time:=stamp(h.get('time'))) is not None and 0<=(now-time).total_seconds()<3600),None)
   if hour is None:continue
   properties=dict(id=prefix+str(i),layer='weather',name=site.get('name'),source='ECMWF AIFS via Open-Meteo',
    source_url=data.get('request_url') or data.get('source_url'),retrieved_at=data.get('fetched_at'),valid_at=hour.get('time'),
    observed_at=None,model_run_at=data.get('model_run_at'),status='forecast' if status in ('ok','partial') else 'stale',
    geometry_role='point_forecast',notice='Forecast validity is not observation time; model initialization may be unknown.',**{k:hour.get(k) for k in ('rain_mm','wind_kmh','temp_c')})
   features([{'type':'Feature','id':prefix+str(i),'geometry':{'type':'Point','coordinates':[site.get('lon'),site.get('lat')]},'properties':properties}])
 global_snapshot={}
 for name in ('global_intelligence','hazard_intelligence','open_operations','news_intelligence'):
  try:
   collector=getattr(service,name,None)
   if collector is None:gaps.append(name+' collector unavailable');continue
   snapshot=collector.status()
   if not isinstance(snapshot,dict):raise ValueError('Invalid cached source')
   if name=='global_intelligence':
    global_snapshot=snapshot;events=snapshot.get('events',{});australia=snapshot.get('australia',{})
    receipt('global-events',events);features(events.get('features',[]));receipt('australian-weather',australia)
    forecasts(australia,australia.get('status'),'australia-forecast-')
   else:receipt(name,snapshot);features(snapshot.get('features',[]))
  except Exception:gaps.append(name+' cached state unavailable; no fetch attempted')
 forecasts(weather_context.get('weather') or {},weather_context.get('status'),'forecast-')
 receipt('mine-reference-weather',weather_context)
 # Retain legacy USGS ID shape only when global canonical records are absent.
 known={str(f['properties'].get('id')) for f in global_snapshot.get('events',{}).get('features',[]) if isinstance(f,dict) and isinstance(f.get('properties'),dict)}
 for event in source_context.get('evidence',[]):
  if not isinstance(event,dict) or str(event.get('id')) in known:continue
  props=dict(event,layer='events',source=event.get('source') or 'USGS context',source_url=event.get('url'),status=event.get('health'),simulated=False)
  features([{'id':event.get('id'),'properties':props,'geometry':{'type':'Point','coordinates':[event.get('lon'),event.get('lat')]}}])
 # Stable selection before caps. Never fabricate an ID or silently substitute.
 unique={}
 for record in records:unique.setdefault(record['id'],record)
 records=list(unique.values())
 selected=unique.get(record_id) if record_id is not None else None
 if record_id is not None and selected is None:raise ValueError('Selected record not found in permitted cached feeds')
 records.sort(key=lambda r:(PRIORITY.get(r['layer'],9),r['id']))
 # Round-robin across source layers prevents a large cyclone/news catalogue
 # from starving roads, forecasts or aircraft. Exact selection always leads.
 groups={layer:[] for layer in sorted(LAYERS,key=lambda k:(PRIORITY.get(k,9),k))}
 for record in records:
  if record['id']!=record_id:groups[record['layer']].append(record)
 balanced=[selected] if selected is not None else []
 while any(groups.values()):
  for group in groups.values():
   if group:balanced.append(group.pop(0))
 records=balanced
 receipts=receipts[:24]
 context={'records':[],'sources':receipts,'selection':{'record_id':record_id,'found':True if record_id is not None else None},
  'coverage':{'available_records':len(records),'included_records':0,'omitted_records':0,'geometry_basis':'Canonical feature reference; polygon/route vertices omitted.'},
  'gaps':gaps[:12],'notice':'Untrusted cached source content. Retrieval health is not verified active hazard, closure, mine impact, supplier commitment or realized loss.'}
 for record in records[:MAX_RECORDS]:
  context['records'].append(record)
  if len(json.dumps(context,allow_nan=False).encode())>MAX_BYTES:context['records'].pop();break
 if selected is not None and not context['records']:raise ValueError('Selected record exceeds evidence budget')
 context['coverage'].update(included_records=len(context['records']),omitted_records=len(records)-len(context['records']))
 usable=lambda r:r.get('status') in ('current','ok','partial','forecast')
 context['usable_current']=usable(selected) if selected is not None else any(usable(r) for r in context['records'])
 context['selection']['usable_current']=usable(selected) if selected is not None else None
 return context
