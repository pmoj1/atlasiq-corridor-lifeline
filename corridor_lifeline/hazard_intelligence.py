"""Bounded public hazard geometry cache. No inferred buffers or impact claims."""
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import gzip
import io
import json
import math
import os
import re
from pathlib import Path
import threading
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

GDACS_BASE='https://www.gdacs.org'
VIC_URL='https://emergency.vic.gov.au/public/osom-geojson.json'
EONET_URL='https://eonet.gsfc.nasa.gov/api/v3/events?status=open&days=30&limit=100'
TERMS='https://www.gdacs.org/documents/2025/GDACS_Terms_of_use_Mar_25.pdf'
VIC_TERMS='https://emergency.vic.gov.au/about-this-site/terms-of-use'
FEEDS={'gdacs-fl':(GDACS_BASE+'/xml/gdacsFL.geojson','floods'),
       'gdacs-wf':(GDACS_BASE+'/xml/gdacsWF.geojson','fires'),
       'gdacs-tc':(GDACS_BASE+'/xml/gdacsTC.geojson','cyclones'),
       'vic':(VIC_URL,None),'eonet':(EONET_URL,None)}
MAX_BYTES=2_000_000
MAX_CACHE_BYTES=5_000_000
MAX_FEATURES=256
MAX_VERTICES=60000
MAX_AGE_SECONDS=3600

def utcnow():return datetime.now(timezone.utc)
def iso(value):return value.astimezone(timezone.utc).isoformat()
def finite(value):return type(value) in (int,float) and math.isfinite(value)
def timestamp(value):
    try:
        result=datetime.fromisoformat(value.replace('Z','+00:00'))
        return result if result.tzinfo else None
    except (ValueError,TypeError,AttributeError):return None

def text(value,limit=300):return str(value)[:limit] if value is not None else None

def polygons(geometry,depth=0,budget=None):
    """Validate structural geometry, preserving holes/dateline coordinates.

    This is not a topology/intersection validity guarantee or a PostGIS repair.
    Only pre-existing polygon children are extracted; no geometry is generated.
    """
    budget=[0] if budget is None else budget
    if not isinstance(geometry,dict) or depth>4:raise ValueError('Invalid geometry nesting')
    kind=geometry.get('type')
    if kind=='GeometryCollection':
        children=geometry.get('geometries')
        if not isinstance(children,list) or len(children)>64:raise ValueError('Invalid collection')
        result=[]
        for child in children:result.extend(polygons(child,depth+1,budget))
        return result
    if kind not in ('Polygon','MultiPolygon'):return []
    coords=geometry.get('coordinates');parts=[coords] if kind=='Polygon' else coords
    if not isinstance(parts,list) or not 1<=len(parts)<=256:raise ValueError('Invalid polygons')
    for part in parts:
        if not isinstance(part,list) or not 1<=len(part)<=64:raise ValueError('Invalid rings')
        for ring in part:
            if not isinstance(ring,list) or not 4<=len(ring)<=20000:raise ValueError('Invalid ring size')
            for point in ring:
                if not isinstance(point,list) or len(point) not in (2,3) or not all(finite(x) for x in point) or not -180<=point[0]<=180 or not -90<=point[1]<=90:
                    raise ValueError('Invalid coordinates')
            if ring[0]!=ring[-1] or len({(p[0],p[1]) for p in ring})<3:raise ValueError('Unclosed or degenerate ring')
            budget[0]+=len(ring)
            if budget[0]>MAX_VERTICES:raise ValueError('Geometry vertex limit')
    return [copy.deepcopy(geometry)]

class AllowedRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        p=urlsplit(newurl)
        if p.scheme!='https' or p.hostname not in ('www.gdacs.org','gdacs.org','emergency.vic.gov.au','eonet.gsfc.nasa.gov') or p.username or p.password or p.port not in (None,443):raise ValueError('Unapproved source redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def read_json(url):
    if url not in {entry[0] for entry in FEEDS.values()} and not re.fullmatch(r'https://www\.gdacs\.org/gdacsapi/api/polygons/getgeometry\?eventtype=FL&eventid=[0-9]{1,12}&episodeid=[0-9]{1,12}',url):raise ValueError('Unapproved source URL')
    request=Request(url,headers={'User-Agent':'AtlasIQ-hazard-evaluation/1.0','Accept':'application/geo+json,application/json','Accept-Encoding':'gzip'})
    with build_opener(AllowedRedirect()).open(request,timeout=8) as response:raw=response.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValueError('Oversize compressed response')
    if raw[:2]==b'\x1f\x8b':
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as source:raw=source.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValueError('Oversize decoded response')
    return json.loads(raw,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite JSON')))

def temporal(properties,now):
    # Offset-free GDACS dates stay raw/unknown. Never substitute retrieval time.
    end=timestamp(properties.get('todate'));start=timestamp(properties.get('fromdate'))
    if end and end<now:return 'historical'
    if start and end and start<=now<=end:return 'current_period_unconfirmed'
    return 'unknown'

def parse_feed(payload,source_id,now=None):
    if source_id=='eonet':return parse_eonet(payload,now)
    now=now or utcnow()
    if source_id not in FEEDS or not isinstance(payload,dict) or payload.get('type')!='FeatureCollection' or not isinstance(payload.get('features'),list):raise ValueError('Invalid provider collection')
    url,default_layer=FEEDS[source_id];result=[];excluded=0;invalid=0;budget=[0]
    generated=payload.get('properties',{}).get('lastUpdated') if source_id=='vic' and isinstance(payload.get('properties'),dict) else None
    if generated is not None and timestamp(generated) is None:raise ValueError('Invalid source update time')
    for index,item in enumerate(payload['features'][:1000]):
        try:
            if not isinstance(item,dict) or not isinstance(item.get('properties'),dict):raise ValueError('Invalid feature')
            p=item['properties']
            if source_id=='vic':
                cap=p.get('cap') if isinstance(p.get('cap'),dict) else {}
                event=text(cap.get('event')) or ''
                if p.get('feedType')!='warning' or 'planned' in event.lower():excluded+=1;continue
                layer='floods' if 'flood' in event.lower() else 'fires' if 'fire' in event.lower() else None
                if layer is None:excluded+=1;continue
                key=text(p.get('id'),100)
                if not key or not key.isdigit():raise ValueError('Invalid warning key')
                role='official_warning_area';raw_role='VicEmergency warning';event_url='https://emergency.vic.gov.au/respond/#!/warning/'+key
                properties={'id':'vic:'+key,'name':text(p.get('location') or event),'source':'State of Victoria, Australia · VicEmergency',
                    'geometry_role':role,'raw_geometry_role':raw_role,'event_url':event_url,'eventtype':event,
                    'eventid':key,'episodeid':None,'provider_action':text(p.get('action')),'provider_status':text(p.get('status')),
                    'alert_level':text(p.get('sourceTitle')),'provider_certainty':text(cap.get('certainty')),
                    'fromdate':text(p.get('created')),'todate':None,'provider_updated_at':text(p.get('updated')),
                    'observed_at':None,'temporal_state':'warning_publication_unconfirmed_active',
                    'attribution':'State of Victoria, Australia','terms_url':VIC_TERMS,
                    'licence_notice':'Local evaluation only: VicEmergency application terms restrict reproduction/public communication, particularly commercial use, without written permission. Deployment rights not established.',
                    'notice':'Published warning area, not observed inundation, burned footprint or verified operational impact. Consult original warning; action may be Threat Is Reduced.'}
            else:
                layer=default_layer;key=text(p.get('eventid'),100)
                raw_role=text(p.get('Class') or p.get('class') or p.get('polygonlabel'))
                if not key or not key.isdigit() or len(key)>12 or p.get('eventtype')!=source_id.split('-')[-1].upper():raise ValueError('Missing or mismatched event identity')
                # Preserve semantics even where provider uses Point_* labels for a polygon.
                lower=(raw_role or '').lower()
                role='modelled_wind_band' if layer=='cyclones' and any(k in lower for k in ('poly_green','poly_orange','poly_red')) else 'forecast_uncertainty_cone' if 'cone' in lower else 'forecast_track_position_area' if layer=='cyclones' and 'point_polygon' in lower else 'reported_affected_area' if lower=='poly_affected' else 'provider_global_context_area' if lower=='poly_global' else 'provider_reported_area'
                ep=text(p.get('episodeid'),60);eventtype=text(p.get('eventtype'),10)
                properties={'id':source_id+':'+key+':'+str(ep)+':'+str(index),'name':text(p.get('name') or p.get('eventname') or p.get('polygonlabel') or raw_role or key),
                    'source':'Global Disaster Awareness and Coordination System, GDACS','geometry_role':role,'raw_geometry_role':raw_role,
                    'eventtype':eventtype,'eventid':key,'episodeid':ep,'event_url':GDACS_BASE+'/report.aspx?eventid='+key+'&eventtype='+str(eventtype)+'&episodeid='+str(ep),
                    'fromdate':text(p.get('fromdate')),'todate':text(p.get('todate')),'provider_updated_at':text(p.get('datemodified') or p.get('datetime')),
                    'original_provider':text(p.get('source')),'polygondate':text(p.get('polygondate')),'polygonlabel':text(p.get('polygonlabel')),'provider_forecast':p.get('forecast') if type(p.get('forecast')) in (bool,str,int) else None,
                    'provider_iscurrent':text(p.get('iscurrent')),'alert_level':text(p.get('alertlevel')),'observed_at':None,
                    'temporal_state':temporal(p,now),'attribution':'Global Disaster Awareness and Coordination System, GDACS','terms_url':TERMS,
                    'date_basis':'Provider dates retained raw; offset-free dates do not establish observed time.',
                    'notice':'Provider reported/modelled geometry; not satellite-confirmed inundation, burned footprint, active closure or verified mine impact. GDACS latest episode does not prove current hazard.'}
            geometry_parts=polygons(item.get('geometry'),budget=budget)
            if not geometry_parts:excluded+=1;continue
            for part_index,geometry in enumerate(geometry_parts):
                if len(result)>=MAX_FEATURES:raise ValueError('Feature limit')
                props=dict(properties,layer=layer,source_id=source_id,source_url=url,retrieved_at=iso(now),simulated=False,status='current',generated_at=generated)
                result.append({'type':'Feature','id':props['id']+':'+str(part_index),'geometry':geometry,'properties':props})
        except (ValueError,TypeError,KeyError,OverflowError):invalid+=1
    gaps=[]
    if invalid:gaps.append(str(invalid)+' invalid or bounded geometry records excluded.')
    if excluded:gaps.append(str(excluded)+' non-polygon or out-of-scope records excluded; no synthetic buffers generated.')
    if len(payload['features'])>1000:gaps.append('Input feature limit reached; coverage incomplete.')
    return {'id':source_id,'source_url':url,'configured':True,'status':'partial' if invalid or len(payload['features'])>1000 else 'ok',
            'retrieved_at':iso(now),'generated_at':generated,'features':result,'count':len(result),'error':None,'gaps':gaps,
            'coverage':'Victoria published flood/fire warning areas only' if source_id=='vic' else 'GDACS global provider polygon subset; point-only events omitted',
            'excluded_count':excluded,'invalid_count':invalid}

def valid_point(coords):
    return (isinstance(coords,list) and len(coords) in (2,3) and all(finite(x) for x in coords)
            and -180<=coords[0]<=180 and -90<=coords[1]<=90)

def safe_reference(value):
    if not isinstance(value,str) or len(value)>2000:return None
    try:
        parsed=urlsplit(value)
        if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None,443):return None
        if any(ord(char)<32 for char in value):return None
        return value
    except ValueError:return None

def parse_eonet(payload,now=None):
    now=now or utcnow()
    if not isinstance(payload,dict) or not isinstance(payload.get('events'),list):raise ValueError('Invalid EONET collection')
    result=[];invalid=0;excluded=0;ambiguous=0;seen=set();budget=[0]
    for event in payload['events'][:100]:
        try:
            if not isinstance(event,dict):raise ValueError('Invalid EONET event')
            key=event.get('id');title=event.get('title')
            if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',key) or key in seen or not isinstance(title,str):raise ValueError('Invalid event identity')
            categories=event.get('categories');sources=event.get('sources');history=event.get('geometry')
            if not isinstance(categories,list) or len(categories)>16 or not isinstance(sources,list) or len(sources)>16 or not isinstance(history,list) or not 1<=len(history)<=1000:raise ValueError('Invalid event metadata')
            cats=[{'id':c['id'],'title':text(c.get('title'))} for c in categories if isinstance(c,dict) and isinstance(c.get('id'),str)]
            ids={c['id'] for c in cats}
            layer='fires' if 'wildfires' in ids else 'floods' if 'floods' in ids else None
            if layer is None and 'severeStorms' in ids:
                if re.search(r'\b(tropical\s+cyclone|hurricane|typhoon)\b',title,re.I):layer='cyclones'
                else:ambiguous+=1
            if layer is None:excluded+=1;continue
            dated=[]
            for geometry in history:
                if not isinstance(geometry,dict):raise ValueError('Invalid geometry history')
                if geometry.get('type') not in ('Point','Polygon'):continue
                stamp=timestamp(geometry.get('date'))
                if stamp is None or (stamp-now).total_seconds()>300:raise ValueError('Invalid geometry date')
                dated.append((stamp,geometry))
            if not dated:raise ValueError('No supported event geometry')
            stamp,latest=max(dated,key=lambda pair:pair[0]);geometry={'type':latest['type'],'coordinates':copy.deepcopy(latest.get('coordinates'))}
            if geometry['type']=='Point':
                if not valid_point(geometry['coordinates']):raise ValueError('Invalid event point')
                role='curated_event_location'
            else:
                polygons(geometry,budget=budget);role='curated_event_area'
            closed=event.get('closed')
            if closed is not None and timestamp(closed) is None:raise ValueError('Invalid closure time')
            references=[{'id':text(source.get('id'),100),'url':url} for source in sources if isinstance(source,dict) and (url:=safe_reference(source.get('url')))]
            link=safe_reference(event.get('link'));seen.add(key)
            props={'id':'eonet:'+key,'name':text(title,500),'title':text(title,500),'layer':layer,'source_id':'eonet',
                'source':'NASA Earth Observatory Natural Event Tracker (EONET)','source_url':EONET_URL,
                'event_url':references[-1]['url'] if references else link,'catalogue_event_url':link,'references':references,
                'categories':cats,'eventtype':','.join(c['id'] for c in cats),'eventid':key,'episodeid':None,
                'closed':closed,'provider_status':'open' if closed is None else 'closed','geometry_role':role,
                'raw_geometry_role':latest['type'],'geometry_date':latest['date'],'provider_updated_at':None,
                'observed_at':None,'fromdate':latest['date'],'todate':closed,'retrieved_at':iso(now),'generated_at':None,
                'temporal_state':'curated_open_unconfirmed_active' if closed is None else 'curated_closed',
                'attribution':'NASA EONET and linked original providers','terms_url':'https://eonet.gsfc.nasa.gov/docs/v3',
                'date_basis':'Curated geometry timestamp; may default to 00:00Z and is not a verified observation time.',
                'simulated':False,'status':'current','notice':'Curated event location/area, not verified active wildfire, flood extent or cyclone impact. Open/closed metadata is approximate; wildfires category can include prescribed fires. Consult original providers.'}
            result.append({'type':'Feature','id':'eonet:'+key,'geometry':geometry,'properties':props})
        except (ValueError,TypeError,KeyError,OverflowError):invalid+=1
    gaps=['EONET is curated event context, not authoritative warnings, continuous coverage or independently verified active hazards.']
    if invalid:gaps.append(str(invalid)+' malformed event records excluded.')
    if excluded:gaps.append(str(excluded)+' unsupported-category event records excluded.')
    if ambiguous:gaps.append(str(ambiguous)+' severe-storm records omitted because no explicit cyclone/hurricane/typhoon classification was supplied.')
    if len(payload['events'])>=100:gaps.append('100-event request cap reached; coverage may be incomplete.')
    return {'id':'eonet','source_url':EONET_URL,'configured':True,'status':'partial' if invalid else 'ok',
        'retrieved_at':iso(now),'generated_at':None,'features':result,'count':len(result),'error':None,'gaps':gaps,
        'coverage':'NASA EONET open events in the last 30 days, at most100 events; latest supplied Point/Polygon only.',
        'excluded_count':excluded,'invalid_count':invalid}

def fetch_hazards():
    """Five fixed public feeds, bounded concurrency; independent failures visible."""
    def fetch(key):
        attempted=iso(utcnow())
        try:
            payload=read_json(FEEDS[key][0]);parsed=parse_feed(payload,key)
            if key=='gdacs-fl' and not parsed['features']:
                # Static flood feed can contain centroids only. Retrieve ONE
                # actual event geometry, never generate buffers around points.
                for item in payload['features']:
                    props=item.get('properties',{}) if isinstance(item,dict) else {}
                    eventid,episodeid=str(props.get('eventid','')),str(props.get('episodeid',''))
                    if eventid.isdigit() and episodeid.isdigit() and len(eventid)<=12 and len(episodeid)<=12:
                        geometry_url=GDACS_BASE+'/gdacsapi/api/polygons/getgeometry?eventtype=FL&eventid='+eventid+'&episodeid='+episodeid
                        parsed['geometry_request_url']=geometry_url
                        try:
                            extra=parse_feed(read_json(geometry_url),key)
                            if not extra['features'] and extra['invalid_count']:
                                raise ValueError('Geometry acquisition returned only invalid records')
                            for feature in extra['features']:
                                feature['properties']['feed_source_url']=FEEDS[key][0];feature['properties']['source_url']=geometry_url
                            parsed['features']=extra['features'];parsed['count']=len(extra['features']);parsed['gaps'].extend(extra['gaps'])
                            parsed['invalid_count']+=extra['invalid_count'];parsed['excluded_count']+=extra['excluded_count']
                            if extra['status']=='partial':parsed['status']='partial'
                            parsed['geometry_request_url']=geometry_url
                        except Exception:
                            parsed.update(status='error',geometry_acquisition_failed=True,last_attempt_at=attempted,error='Per-event flood geometry acquisition failed; no new polygon coverage established.')
                            parsed['gaps'].append('Bounded per-event flood geometry request failed; retained prior polygons, if any, are stale. Centroids were not buffered.')
                        parsed['gaps'].append('Only one flood event geometry requested per refresh; global coverage remains incomplete.')
                        break
            return parsed
        except Exception:return {'id':key,'source_url':FEEDS[key][0],'configured':True,'status':'error','retrieved_at':None,'last_attempt_at':attempted,'features':[],'error':'Public hazard feed could not be fetched or validated.','gaps':['No current geometry confirmed from this source.']}
    with ThreadPoolExecutor(max_workers=4,thread_name_prefix='hazard-source') as pool:
        return {'sources':list(pool.map(fetch,FEEDS))}

class HazardIntelligence:
    def __init__(self,path,fetch_fn=None,clock=None):
        self.path=Path(path);self.fetch_fn=fetch_fn or fetch_hazards;self.clock=clock or utcnow
        self.condition=threading.Condition();self.checking=False;self.closed=False;self.enabled=False
        self.thread=None;self.scheduler=None;self.interval_seconds=900;self.next_check_at=None;self.error=None
        self.state={'version':1,'sources':[],'fetched_at':None}
        try:
            with self.path.open('rb') as source:raw=source.read(MAX_CACHE_BYTES+1)
            if len(raw)>MAX_CACHE_BYTES:raise ValueError('Cache too large')
            candidate=json.loads(raw,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite JSON')))
            self._validate(candidate);self.state=candidate
        except FileNotFoundError:pass
        except (ValueError,OSError,TypeError,KeyError):self.error='Saved hazard cache unavailable; no current geometry established.'
    def _validate(self,value):
        if not isinstance(value,dict) or not isinstance(value.get('sources'),list) or len(value['sources'])>len(FEEDS):raise ValueError('Invalid source cache')
        seen=set()
        for source in value['sources']:
            if not isinstance(source,dict) or source.get('id') not in FEEDS or source['id'] in seen:raise ValueError('Invalid source identity')
            seen.add(source['id'])
            if source.get('status') not in ('ok','partial','error','stale'):raise ValueError('Invalid source status')
            if not isinstance(source.get('features'),list) or len(source['features'])>MAX_FEATURES:raise ValueError('Invalid feature list')
            gaps=source.get('gaps',[])
            if not isinstance(gaps,list) or len(gaps)>30 or any(not isinstance(gap,str) or len(gap)>2000 for gap in gaps):raise ValueError('Invalid source gaps')
            for feature in source['features']:
                if not isinstance(feature,dict) or feature.get('type')!='Feature' or not isinstance(feature.get('properties'),dict) or feature['properties'].get('layer') not in ('floods','fires','cyclones'):raise ValueError('Invalid cached geometry')
                geometry=feature.get('geometry')
                if source['id']=='eonet' and isinstance(geometry,dict) and geometry.get('type')=='Point':
                    if not valid_point(geometry.get('coordinates')):raise ValueError('Invalid EONET point')
                elif not polygons(geometry):raise ValueError('Invalid cached geometry')
        if len(json.dumps(value,allow_nan=False).encode())>MAX_CACHE_BYTES:raise ValueError('Cache too large')
    def status(self):
        with self.condition:
            result=copy.deepcopy(self.state);features=[];now=self.clock();sources=[]
            for source in result['sources']:
                retrieved=timestamp(source.get('retrieved_at'));stale=source.get('error') is not None or retrieved is None or not -300<=(now-retrieved).total_seconds()<=MAX_AGE_SECONDS
                if source.get('generated_at'):
                    generated=timestamp(source['generated_at']);stale=stale or generated is None or not -300<=(now-generated).total_seconds()<=MAX_AGE_SECONDS
                if stale and source['status']!='error':source['status']='stale'
                for feature in source['features']:
                    p=feature['properties'];p['status']='stale' if stale else 'current';p['retrieval_health']=p['status']
                    # This health is source recency, never an active-hazard declaration.
                    features.append(feature)
                sources.append({key:value for key,value in source.items() if key!='features'})
            layers=[]
            for layer in ('floods','fires','cyclones'):
                selected=[f for f in features if f['properties']['layer']==layer]
                relevant=[s for s in sources if FEEDS[s['id']][1]==layer or s['id']=='vic' and layer in ('floods','fires') or s['id']=='eonet']
                health=[source['status'] for source in relevant]
                degraded=any(value in ('partial','error','stale') for value in health)
                if selected:status='partial' if degraded else 'ok'
                elif health and all(value=='error' for value in health):status='error'
                elif health and all(value=='stale' for value in health):status='stale'
                elif degraded:status='partial'
                elif any(value=='ok' for value in health):status='empty'
                else:status='unavailable'
                if selected and all(f['properties']['status']=='stale' for f in selected):status='stale'
                layers.append({'id':layer,'name':layer.title()+' reports / provider areas','configured':True,'available':bool(selected),'status':status,'count':len(selected),
                    'geometry_counts':{kind:sum(f['geometry']['type']==kind for f in selected) for kind in ('Point','Polygon','MultiPolygon')},
                    'geometry_role_counts':{role:sum(f['properties'].get('geometry_role')==role for f in selected) for role in sorted({f['properties'].get('geometry_role','unknown') for f in selected})},
                    'source':'GDACS / State of Victoria / NASA EONET (where supported)','coverage':'Provider area and curated event-location subset; Victoria warnings cover Victoria only. Not comprehensive national/global hazard coverage.',
                    'notice':'Curated locations and reported, warning or model areas; not confirmed active hazards, inundation/burned footprints or operational closures.',
                    'gaps':[g for source in relevant for g in source.get('gaps',[])]+([] if selected else ['No event location or polygon geometry available in retained source records.'])})
            states=[s['status'] for s in sources]
            overall='checking' if self.checking else 'storage_error' if self.error else 'not_checked' if not sources else 'partial' if any(s in ('error','partial','stale') for s in states) and any(s in ('ok','partial') for s in states) else 'error' if all(s=='error' for s in states) else 'stale' if 'stale' in states else 'ok'
            return {'status':overall,'checking':self.checking,'enabled':self.enabled,'scheduler_alive':bool(self.scheduler and self.scheduler.is_alive()),
                'next_check_at':self.next_check_at,'interval_seconds':self.interval_seconds,'fetched_at':result.get('fetched_at'),'error':self.error,
                'features':features,'layers':layers,'sources':sources,'notice':'Real provider geometry only. Retrieval health is separate from hazard validity. No PostGIS exposure or verified operational impact.'}
    def refresh(self):
        with self.condition:
            if self.closed:raise ValueError('Hazard cache is closed')
            if not self.checking:
                self.checking=True;self.thread=threading.Thread(target=self._run,name='AtlasIQ-hazard-refresh',daemon=True);self.thread.start()
        return self.status()
    def _persist(self):
        self._validate(self.state);raw=json.dumps(self.state,allow_nan=False).encode()
        self.path.parent.mkdir(parents=True,exist_ok=True);temporary=self.path.with_name(self.path.name+'.tmp')
        try:
            with temporary.open('wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
            temporary.replace(self.path)
        finally:temporary.unlink(missing_ok=True)
    def _run(self):
        try:
            try:result=self.fetch_fn();self._validate(result)
            except Exception:
                with self.condition:
                    for source in self.state['sources']:source.update(error='Latest hazard refresh failed; retained geometry is not confirmed current.',status='stale' if source['features'] else 'error')
                    if not self.state['sources']:
                        self.state['sources']=[{'id':key,'source_url':url,'status':'error','features':[],'error':'Hazard source unavailable.','gaps':['No current geometry confirmed.']} for key,(url,_) in FEEDS.items()]
                result=None
            with self.condition:
                if result is not None:
                    old={source['id']:source for source in self.state['sources']};merged=[]
                    for source in result['sources']:
                        if source.get('status')=='error' and source['id'] in old:
                            prior=copy.deepcopy(old[source['id']]);prior.update(status='stale' if prior['features'] else 'error',error=source.get('error'),last_attempt_at=source.get('last_attempt_at'))
                            prior['gaps']=list(dict.fromkeys(prior.get('gaps',[])+source.get('gaps',[])))[:30]
                            if source.get('geometry_acquisition_failed'):
                                prior['geometry_acquisition_failed']=True
                                prior['geometry_request_url']=source.get('geometry_request_url')
                            merged.append(prior)
                        else:merged.append(source)
                    self.state={'version':1,'sources':merged,'fetched_at':iso(self.clock())}
                try:self._persist();self.error=None
                except (OSError,ValueError,TypeError):self.error='Hazard cache could not be saved; new data may not survive restart.'
        finally:
            with self.condition:self.checking=False;self.condition.notify_all()
    def start(self,interval_seconds=900):
        if type(interval_seconds) not in (int,float) or not math.isfinite(interval_seconds) or not 60<=interval_seconds<=86400:raise ValueError('Hazard interval must be from 60 through 86400 seconds')
        with self.condition:
            if self.closed:raise ValueError('Hazard cache is closed')
            self.interval_seconds=interval_seconds;self.enabled=True
            if not self.scheduler or not self.scheduler.is_alive():self.scheduler=threading.Thread(target=self._schedule,name='AtlasIQ-hazard-scheduler',daemon=True);self.scheduler.start()
        return self.status()
    def _schedule(self):
        while True:
            with self.condition:
                if self.closed:return
            try:self.refresh()
            except ValueError:return
            with self.condition:
                if self.closed:return
                self.next_check_at=iso(self.clock()+timedelta(seconds=self.interval_seconds))
                if self.condition.wait_for(lambda:self.closed,timeout=self.interval_seconds):return
    def close(self):
        with self.condition:
            self.closed=True;self.enabled=False;self.next_check_at=None;thread=self.thread;scheduler=self.scheduler;self.condition.notify_all()
        if scheduler and scheduler is not threading.current_thread():scheduler.join(timeout=1)
        if thread and thread is not threading.current_thread():thread.join(timeout=17)
