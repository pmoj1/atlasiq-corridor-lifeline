"""Fixed public WA road notices and Perth ADS-B cache; no position interpolation."""
import copy
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
import gzip
import io
import json
import math
import os
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

ROADS_URL='https://services2.arcgis.com/cHGEnmsJ165IBJRM/arcgis/rest/services/WebEoc_RoadClosures/FeatureServer/4/query?where=1%3D1&outFields=Id,Location,IncidentTy,ClosureTyp,EntryDate,UpdateDate,Road,Region,TrafficImp,SeeMoreUrl&outSR=4326&f=geojson&resultRecordCount=100'
AIRCRAFT_URL='https://api.adsb.lol/v2/lat/-31.95/lon/115.86/dist/250'
URLS={'roads':ROADS_URL,'aircraft':AIRCRAFT_URL}
MAX_BYTES=2_000_000
MAX_CACHE_BYTES=5_000_000
MAX_AIRCRAFT=1000
AIRCRAFT_BUDGET=400

def utcnow():return datetime.now(timezone.utc)
def iso(value):return value.astimezone(timezone.utc).isoformat()
def finite(value):return type(value) in (int,float) and math.isfinite(value)
def timestamp(value):
    try:
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        return parsed if parsed.tzinfo else None
    except (ValueError,TypeError,AttributeError):return None

def text(value,limit=1000):return str(value)[:limit] if value is not None else None

class AllowedRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        target=urlsplit(newurl);original=urlsplit(req.full_url)
        if target.scheme!='https' or target.hostname!=original.hostname or target.hostname not in ('services2.arcgis.com','api.adsb.lol') or target.username or target.password or target.port not in (None,443):raise ValueError('Unapproved public-source redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def read_json(url):
    if url not in URLS.values():raise ValueError('Unapproved public source URL')
    req=Request(url,headers={'User-Agent':'AtlasIQ-open-operations/1.0','Accept':'application/json,application/geo+json','Accept-Encoding':'gzip'})
    with build_opener(AllowedRedirect()).open(req,timeout=8) as response:raw=response.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValueError('Oversize compressed public-source response')
    if raw[:2]==b'\x1f\x8b':
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as source:raw=source.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValueError('Oversize decoded public-source response')
    return json.loads(raw,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite JSON')))

def geometry(value):
    if not isinstance(value,dict):raise ValueError('Missing geometry')
    kind=value.get('type');coords=value.get('coordinates')
    if kind=='Point':parts=[[coords]]
    elif kind=='LineString':parts=[coords]
    elif kind=='MultiLineString':parts=coords
    else:raise ValueError('Unsupported road geometry')
    if not isinstance(parts,list) or not 1<=len(parts)<=100:raise ValueError('Invalid geometry parts')
    total=0
    for part in parts:
        if not isinstance(part,list) or len(part)<(1 if kind=='Point' else 2):raise ValueError('Invalid line')
        for point in part:
            if not isinstance(point,list) or len(point) not in (2,3) or not all(finite(v) for v in point) or not -180<=point[0]<=180 or not -90<=point[1]<=90:raise ValueError('Invalid coordinates')
            total+=1
            if total>20000:raise ValueError('Geometry vertex limit')
    return copy.deepcopy(value)

def parse_roads(payload,now=None):
    now=now or utcnow()
    if not isinstance(payload,dict) or payload.get('type')!='FeatureCollection' or not isinstance(payload.get('features'),list):raise ValueError('Invalid WA road collection')
    features=[];invalid=0
    for row in payload['features'][:100]:
        try:
            p=row['properties'];key=p['Id']
            if not isinstance(p,dict) or type(key) not in (str,int):raise ValueError('Missing road ID')
            props={'id':'wa-road:'+str(key),'layer':'roads','name':text(p.get('Location') or p.get('Road') or key),
                'source':'Main Roads Western Australia / ArcGIS','source_url':ROADS_URL,'attribution':'Main Roads Western Australia, CC BY 4.0',
                'license':'CC BY 4.0','retrieved_at':iso(now),'observed_at':None,'provider_updated_raw':text(p.get('UpdateDate')),
                'provider_entered_raw':text(p.get('EntryDate')),'provider_time_basis':'Provider raw date has no explicit timezone; not promoted to an observation timestamp.',
                'closure_type':text(p.get('ClosureTyp')),'incident_type':text(p.get('IncidentTy')),'traffic_impact':text(p.get('TrafficImp')),
                'road':text(p.get('Road')),'region':text(p.get('Region')),'event_url':text(p.get('SeeMoreUrl')),
                'status':'current','simulated':False,'geometry_role':'official_road_notice_geometry',
                'notice':'Actual provider notice. Closure type is retained; a notice does not necessarily mean the road is closed.'}
            features.append({'type':'Feature','id':props['id'],'geometry':geometry(row['geometry']),'properties':props})
        except (ValueError,TypeError,KeyError):invalid+=1
    return {'id':'roads','source_url':ROADS_URL,'status':'partial' if invalid or len(payload['features'])>100 or payload.get('exceededTransferLimit') else 'ok',
        'retrieved_at':iso(now),'features':features,'invalid_features':invalid,'error':None,
        'gaps':['WA-only provider notice coverage; capped at 100. No comprehensive road closure guarantee.','Provider local date strings have no explicit timezone.'],
        'attribution':'Main Roads Western Australia, CC BY 4.0'}

def parse_aircraft(payload,now=None):
    now=now or utcnow()
    if not isinstance(payload,dict) or not isinstance(payload.get('ac'),list) or not finite(payload.get('now')):raise ValueError('Invalid ADS-B response')
    epoch=payload['now']/1000 if payload['now']>=100_000_000_000 else payload['now']
    try:generated=datetime.fromtimestamp(epoch,timezone.utc)
    except (ValueError,OverflowError,OSError):raise ValueError('Invalid aircraft source time') from None
    if payload.get('msg') not in (None,'No error'):raise ValueError('Aircraft provider returned an error')
    features=[];invalid=0
    for row in payload['ac'][:MAX_AIRCRAFT]:
        try:
            if not isinstance(row,dict) or not isinstance(row.get('hex'),str) or not row['hex']:raise ValueError('Missing aircraft ID')
            geo=geometry({'type':'Point','coordinates':[row.get('lon'),row.get('lat')]})
            age=row.get('seen_pos');observed=generated-timedelta(seconds=age) if finite(age) and 0<=age<=86400 else None
            props={'id':'adsb:'+row['hex'][:32],'layer':'aircraft','name':text(row.get('flight') or row['hex'],80).strip(),
                'hex':row['hex'][:32],'registration':text(row.get('r'),80),'aircraft_type':text(row.get('t'),80),
                'position_source':text(row.get('type'),80),'source':'ADSB.lol','source_url':AIRCRAFT_URL,'attribution':'ADSB.lol contributors, ODbL 1.0',
                'license':'ODbL 1.0','retrieved_at':iso(now),'observed_at':iso(observed) if observed else None,'provider_generated_at':iso(generated),
                'seen_pos_seconds':age if finite(age) else None,'altitude_baro_ft':row.get('alt_baro') if finite(row.get('alt_baro')) else None,
                'ground_speed_knots':row.get('gs') if finite(row.get('gs')) else None,'track_degrees':row.get('track') if finite(row.get('track')) else None,
                'status':'current' if observed and -5<=(now-observed).total_seconds()<=120 else 'stale','simulated':False,'geometry_role':'reported_last_aircraft_position',
                'notice':'Last provider-reported position, never interpolated. Perth-centred 250 nautical-mile query only; not global or complete aircraft coverage.'}
            features.append({'type':'Feature','id':props['id'],'geometry':geo,'properties':props})
        except (ValueError,TypeError,KeyError,OverflowError):invalid+=1
    return {'id':'aircraft','source_url':AIRCRAFT_URL,'status':'partial' if invalid or len(payload['ac'])>MAX_AIRCRAFT else 'ok',
        'retrieved_at':iso(now),'provider_generated_at':iso(generated),'features':features,'invalid_features':invalid,'error':None,
        'gaps':['Receiver-dependent coverage within 250 nautical miles of Perth. Positions older than 120 seconds are stale.','Free provider tier: 500 requests/day/IP; local rolling budget is 400, including failed attempts. Other IP users are not measurable here.'],
        'attribution':'ADSB.lol contributors, ODbL 1.0'}

class OpenOperations:
    def __init__(self,path,fetch_roads_fn=None,fetch_aircraft_fn=None,clock=None):
        self.path=Path(path);self.quota_recovery_required=False;self.clock=clock or utcnow;self.fetchers={'roads':fetch_roads_fn or (lambda:read_json(ROADS_URL)),'aircraft':fetch_aircraft_fn or (lambda:read_json(AIRCRAFT_URL))}
        self.condition=threading.Condition();self.checking=False;self.closed=False;self.enabled=False;self.scheduler=None;self.thread=None;self.next_check_at=None;self.interval_seconds=900;self.error=None
        self.state={'version':1,'fetched_at':None,'sources':[],'aircraft_attempts':[],'aircraft_retry_at':None,'aircraft_quota_recovery_required':False}
        try:
            with self.path.open('rb') as source:raw=source.read(MAX_CACHE_BYTES+1)
            if len(raw)>MAX_CACHE_BYTES:raise ValueError('Oversize cache')
            value=json.loads(raw,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite cache')));self._validate(value);self.state=value;self.quota_recovery_required=value.get('aircraft_quota_recovery_required',False)
            if self.quota_recovery_required:self.error='Aircraft quota ledger requires explicit operator recovery; aircraft refresh is disabled.'
        except FileNotFoundError:pass
        except (OSError,ValueError,TypeError,KeyError):
            self.quota_recovery_required=True;self.state['aircraft_quota_recovery_required']=True
            self.error='Saved aircraft quota ledger unavailable; explicit operator recovery required. Aircraft requests are disabled; road refresh remains available.'
    def _validate(self,value):
        if not isinstance(value,dict) or value.get('version')!=1 or not isinstance(value.get('sources'),list) or len(value['sources'])>2:raise ValueError('Invalid cache')
        if 'aircraft_attempts' not in value or type(value.get('aircraft_quota_recovery_required',False)) is not bool:raise ValueError('Missing or invalid quota ledger')
        attempts=value['aircraft_attempts']
        if not isinstance(attempts,list) or len(attempts)>AIRCRAFT_BUDGET or any(timestamp(t) is None for t in attempts):raise ValueError('Invalid quota ledger')
        if value.get('aircraft_retry_at') is not None and timestamp(value['aircraft_retry_at']) is None:raise ValueError('Invalid retry time')
        ids=set()
        for source in value['sources']:
            if not isinstance(source,dict):raise ValueError('Invalid source cache')
            key=source.get('id')
            if key not in URLS or key in ids or source.get('status') not in ('ok','partial','error','stale','rate_limited','not_checked'):raise ValueError('Invalid source cache')
            ids.add(key)
            if not isinstance(source.get('features'),list) or len(source['features'])>(100 if key=='roads' else MAX_AIRCRAFT):raise ValueError('Invalid cached feature limit')
            for feature in source['features']:
                if not isinstance(feature,dict) or feature.get('type')!='Feature' or not isinstance(feature.get('properties'),dict) or feature['properties'].get('layer')!=key:raise ValueError('Invalid cached feature')
                geometry(feature.get('geometry'))
        if len(json.dumps(value,allow_nan=False).encode())>MAX_CACHE_BYTES:raise ValueError('Oversize cache')
    def _persist(self):
        self._validate(self.state);raw=json.dumps(self.state,allow_nan=False).encode();self.path.parent.mkdir(parents=True,exist_ok=True);tmp=self.path.with_name(self.path.name+'.tmp')
        try:
            with tmp.open('wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
            tmp.replace(self.path)
        finally:tmp.unlink(missing_ok=True)
    def _aircraft_permit(self):
        if self.quota_recovery_required:raise ValueError('Aircraft quota ledger requires explicit operator recovery; no request sent.')
        now=self.clock();attempts=[t for t in self.state.get('aircraft_attempts',[]) if timestamp(t)>now-timedelta(hours=24)]
        self.state['aircraft_attempts']=attempts
        retry=timestamp(self.state.get('aircraft_retry_at'))
        if retry and retry>now:raise ValueError('Aircraft provider Retry-After is active; no request sent.')
        if attempts and (now-max(timestamp(t) for t in attempts)).total_seconds()<60:raise ValueError('Aircraft minimum 60-second attempt interval; no request sent.')
        if len(attempts)>=AIRCRAFT_BUDGET:raise ValueError('Aircraft local 400-attempt rolling 24-hour budget reached; no request sent.')
        self.state['aircraft_attempts'].append(iso(now));self._persist()
    def refresh(self):
        with self.condition:
            if self.closed:raise ValueError('Public-operation cache is closed')
            if not self.checking:self.checking=True;self.thread=threading.Thread(target=self._run,name='AtlasIQ-open-operations',daemon=True);self.thread.start()
        return self.status()
    def _run(self):
        try:
            for key in URLS:
                with self.condition:
                    if self.closed:return
                try:
                    if key=='aircraft':
                        with self.condition:self._aircraft_permit()
                    payload=self.fetchers[key]();source=(parse_roads if key=='roads' else parse_aircraft)(payload,self.clock())
                except Exception as error:
                    retry_at=None
                    if key=='aircraft' and isinstance(error,HTTPError) and error.code==429:
                        header=error.headers.get('Retry-After','') if error.headers else ''
                        try:delay=float(header);delay=delay if math.isfinite(delay) and delay>=0 else 3600;retry_at=self.clock()+timedelta(seconds=delay)
                        except (ValueError,OverflowError):
                            try:retry_at=parsedate_to_datetime(header);retry_at=retry_at if retry_at.tzinfo else None
                            except (ValueError,TypeError,OverflowError):pass
                        retry_at=retry_at or self.clock()+timedelta(hours=1)
                    message=str(error) if isinstance(error,ValueError) and ('no request sent' in str(error)) else 'Public operation feed could not be fetched or validated.'
                    with self.condition:
                        source=copy.deepcopy(next((s for s in self.state['sources'] if s['id']==key),{'id':key,'source_url':URLS[key],'features':[],'retrieved_at':None,'gaps':[]}))
                        if isinstance(error,ValueError) and 'no request sent' in message:
                            source.update(quota_notice=message,request_blocked_at=iso(self.clock()))
                            source.setdefault('status','not_checked')
                        else:source.update(status='stale' if source['features'] else 'error',error=message,last_attempt_at=iso(self.clock()))
                        if retry_at:self.state['aircraft_retry_at']=iso(retry_at)
                with self.condition:
                    self.state['sources']=[s for s in self.state['sources'] if s['id']!=key]+[source]
            with self.condition:
                self.state['fetched_at']=iso(self.clock())
                try:
                    self._persist();self.error='Aircraft quota ledger requires explicit operator recovery; aircraft refresh is disabled.' if self.quota_recovery_required else None
                except (OSError,ValueError,TypeError):self.error='Public operation cache could not be saved; new data may not survive restart.'
        finally:
            with self.condition:self.checking=False;self.condition.notify_all()
    def status(self):
        with self.condition:
            now=self.clock();features=[];receipts=[]
            for source in copy.deepcopy(self.state['sources']):
                fetched=timestamp(source.get('retrieved_at'));stale=bool(source.get('error')) or fetched is None or not -300<=(now-fetched).total_seconds()<=3600
                for feature in source.pop('features'):
                    p=feature['properties'];observed=timestamp(p.get('observed_at'));old=stale or source['id']=='aircraft' and (observed is None or not -5<=(now-observed).total_seconds()<=120)
                    p['status']='stale' if old else 'current';p['retrieval_health']='stale' if stale else 'current';features.append(feature)
                if stale and source['status']!='error':source['status']='stale'
                if source['id']=='aircraft' and any(f['properties']['layer']=='aircraft' and f['properties']['status']=='stale' for f in features):source['status']='stale'
                receipts.append(source)
            layers=[]
            for key,name in [('roads','WA road notices'),('aircraft','Perth-area reported aircraft positions')]:
                rows=[f for f in features if f['properties']['layer']==key];receipt=next((s for s in receipts if s['id']==key),{})
                layers.append({'id':key,'name':name,'configured':True,'available':bool(rows),'status':receipt.get('status','not_checked'),'count':len(rows),'total_count':len(rows),'source':'Main Roads WA' if key=='roads' else 'ADSB.lol','source_url':URLS[key],'retrieved_at':receipt.get('retrieved_at'),'error':receipt.get('error'),'quota_notice':receipt.get('quota_notice'),'coverage':'Western Australia road notices, max 100' if key=='roads' else '250 nautical miles centred on Perth; receiver-dependent, never global','notice':'Provider notice ClosureTyp retained; not all notices are closures.' if key=='roads' else 'Reported last positions only; stale after 120 seconds; no interpolation.','requirements':'No account/key required; attribution/licence and provider limits apply.'})
            states=[s['status'] for s in receipts];overall='checking' if self.checking else 'storage_error' if self.error else 'not_checked' if not states else 'ok' if all(s=='ok' for s in states) else 'partial'
            attempts=self.state.get('aircraft_attempts',[])
            return {'status':overall,'checking':self.checking,'enabled':self.enabled,'scheduler_alive':bool(self.scheduler and self.scheduler.is_alive()),'next_check_at':self.next_check_at,'interval_seconds':self.interval_seconds,'fetched_at':self.state.get('fetched_at'),'error':self.error,'features':features,'layers':layers,'sources':receipts,'aircraft_quota':{'recovery_required':self.quota_recovery_required,'recovery_notice':'Explicit operator recovery is required before further aircraft requests; do not reset an unknown usage budget.' if self.quota_recovery_required else None,'attempts_last_24h':None if self.quota_recovery_required else sum(timestamp(t)>now-timedelta(hours=24) for t in attempts),'local_limit':AIRCRAFT_BUDGET,'provider_ip_daily_limit':500,'minimum_attempt_interval_seconds':60,'retry_at':self.state.get('aircraft_retry_at'),'scope':'Local ledger only; other users of this IP are not measurable.'}}
    def start(self,interval_seconds=900):
        if not finite(interval_seconds) or not 60<=interval_seconds<=86400:raise ValueError('Interval must be between 60 and 86400 seconds')
        with self.condition:
            if self.closed:raise ValueError('Public-operation cache is closed')
            self.interval_seconds=interval_seconds;self.enabled=True
            if not self.scheduler or not self.scheduler.is_alive():self.scheduler=threading.Thread(target=self._schedule,name='AtlasIQ-open-operations-scheduler',daemon=True);self.scheduler.start()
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
        with self.condition:self.closed=True;self.enabled=False;self.next_check_at=None;thread=self.thread;scheduler=self.scheduler;self.condition.notify_all()
        if scheduler and scheduler is not threading.current_thread():scheduler.join(timeout=1)
        if thread and thread is not threading.current_thread():thread.join(timeout=18)
