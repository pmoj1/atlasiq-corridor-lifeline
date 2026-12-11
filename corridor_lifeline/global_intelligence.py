"""Explicit, bounded public context refresh with durable read-only map snapshots.

Global means USGS worldwide catalogue context, not all global intelligence.
Australian weather is a separate 17-reference-point forecast cache. No mines,
tracking, warning polygons or operational consequences are invented here.
"""
import copy
from datetime import datetime, timezone, timedelta
import json
import math
import os
from pathlib import Path
import threading
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from .mining_monitor import fetch_australia_weather, _timestamp, _valid_snapshot, _current_forecast_coverage

USGS_URL = 'https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_week.geojson'
MAX_BYTES = 2_000_000
MAX_FEATURES = 2000
MAX_CACHE_BYTES = 4_000_000
SOURCE_MAX_AGE_SECONDS = 1800

def utcnow():
    return datetime.now(timezone.utc)

def _iso(value):
    return value.astimezone(timezone.utc).isoformat()

def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)

def _milliseconds(value):
    if not _finite(value): raise ValueError('Invalid provider timestamp')
    return datetime.fromtimestamp(value / 1000, timezone.utc)

def _coordinate(value):
    return (isinstance(value, list) and len(value)>=2 and _finite(value[0]) and _finite(value[1])
            and -180<=value[0]<=180 and -90<=value[1]<=90)

class _USGSRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed=urlsplit(newurl)
        if parsed.scheme!='https' or parsed.hostname!='earthquake.usgs.gov' or parsed.username or parsed.password or parsed.port not in (None,443):
            raise ValueError('Unapproved public source redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def parse_events(payload, now=None):
    now=now or utcnow()
    if not isinstance(payload,dict) or payload.get('type')!='FeatureCollection' or not isinstance(payload.get('features'),list):
        raise ValueError('Expected USGS FeatureCollection')
    metadata=payload.get('metadata')
    if not isinstance(metadata,dict): raise ValueError('Missing USGS metadata')
    generated=_milliseconds(metadata.get('generated'))
    if (generated-now).total_seconds()>300: raise ValueError('Future feed timestamp')
    features=[];rejected=0;seen=set()
    for item in payload['features'][:MAX_FEATURES]:
        try:
            if not isinstance(item,dict): raise ValueError('Malformed event')
            p,g=item['properties'],item['geometry'];key=item['id']
            if not isinstance(p,dict) or not isinstance(g,dict) or g.get('type')!='Point' or not _coordinate(g.get('coordinates')):
                raise ValueError('Invalid point')
            if not isinstance(key,str) or not 1<=len(key)<=160 or key in seen: raise ValueError('Invalid or duplicate event ID')
            observed,updated=_milliseconds(p['time']),_milliseconds(p['updated'])
            if max((observed-now).total_seconds(),(updated-now).total_seconds())>300 or not _finite(p.get('mag')):
                raise ValueError('Invalid event time or magnitude')
            source_url=p.get('url');parsed=urlsplit(source_url) if isinstance(source_url,str) else None
            if not parsed or parsed.scheme!='https' or parsed.hostname!='earthquake.usgs.gov' or parsed.username or parsed.password or parsed.port not in (None,443):
                source_url='https://earthquake.usgs.gov/earthquakes/map/'
            coordinates=g['coordinates'];seen.add(key)
            props={'id':key,'layer':'events','name':str(p.get('place') or 'Unnamed earthquake')[:500],
                   'source':'USGS earthquake catalogue','source_id':'usgs-global','source_url':source_url,
                   'feed_url':USGS_URL,'observed_at':_iso(observed),'updated_at':_iso(updated),
                   'retrieved_at':_iso(now),'generated_at':_iso(generated),'magnitude':p['mag'],
                   'simulated':False,'category':'earthquake','status':'not_checked',
                   'max_age_hours':168,'notice':'Reported earthquake context; no verified damage, closure or mine impact.'}
            if len(coordinates)>2 and _finite(coordinates[2]):props['depth_km']=coordinates[2]
            features.append({'type':'Feature','id':'usgs:'+key,'geometry':{'type':'Point','coordinates':coordinates[:2]},'properties':props})
        except (KeyError,ValueError,TypeError,OverflowError,OSError):rejected+=1
    truncated=max(0,len(payload['features'])-MAX_FEATURES)
    return {'status':'partial' if rejected or truncated else 'ok','configured':True,'available':True,
            'source_id':'usgs-global','source':'USGS M2.5+ worldwide catalogue · past 7 days','source_url':USGS_URL,
            'generated_at':_iso(generated),'fetched_at':_iso(now),'features':features,'count':len(features),
            'total_count':len(payload['features']),'rejected_count':rejected,'truncated_count':truncated,
            'error':None,'gaps':([f'{rejected} malformed or duplicate records excluded.'] if rejected else [])+
                ([f'{truncated} records excluded by the bounded feed limit.'] if truncated else []),
            'coverage':'Worldwide reported earthquakes M2.5+ from the last 7 days; not comprehensive hazards, transport or tracking.',
            'notice':'An empty or distant catalogue is not an operational all-clear.'}

def fetch_events():
    request=Request(USGS_URL,headers={'User-Agent':'AtlasIQ-global-context/1.0','Accept':'application/geo+json,application/json'})
    with build_opener(_USGSRedirect()).open(request,timeout=10) as response:
        raw=response.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValueError('Oversize global catalogue')
    return parse_events(json.loads(raw,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON'))))

class GlobalIntelligence:
    def __init__(self,path,fetch_events_fn=None,fetch_australia_fn=None,clock=None):
        self.path=Path(path);self.clock=clock or utcnow
        self.fetch_events_fn=fetch_events_fn or fetch_events
        self.fetch_australia_fn=fetch_australia_fn or fetch_australia_weather
        self.condition=threading.Condition();self.closed=False;self.checking=False;self.thread=None
        self.refresh_sources=None;self.scheduler=None;self.enabled=False;self.interval_seconds=900;self.next_check_at=None
        self.storage_error=None;self.state={'version':1,'events':self._empty('events'),'australia':self._empty('australia')}
        try:
            with self.path.open('rb') as source:raw=source.read(MAX_CACHE_BYTES+1)
            if len(raw)>MAX_CACHE_BYTES:raise ValueError('Oversize cache')
            saved=json.loads(raw,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
            if not isinstance(saved,dict) or saved.get('version')!=1:raise ValueError('Invalid cache')
            for name in ('events','australia'):
                self._validate(name,saved[name],allow_empty=True)
            self.state=saved
        except FileNotFoundError:pass
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            self.storage_error='Saved global context unavailable; explicit refresh required. No current coverage established.'

    @staticmethod
    def _empty(name):
        return {'status':'not_checked','configured':True,'available':False,'features':[],'sites':[],
                'count':0,'fetched_at':None,'generated_at':None,'model_run_at':None,'last_attempt_at':None,
                'last_success_at':None,'error':None,'gaps':['No cached '+name+' data; explicit refresh required.']}

    def _validate(self,name,value,allow_empty=False):
        if not isinstance(value,dict):raise ValueError('Invalid source snapshot')
        if value.get('status') not in ('not_checked','error','unavailable','ok','partial','stale'):raise ValueError('Invalid source status')
        gaps=value.get('gaps',[])
        if not isinstance(gaps,list) or len(gaps)>30 or any(not isinstance(gap,str) or len(gap)>2000 for gap in gaps):raise ValueError('Invalid source gaps')
        if allow_empty and not value.get('fetched_at'):
            if value.get('features') or value.get('sites'):raise ValueError('Missing source timestamp')
            return
        if _timestamp(value.get('fetched_at')) is None:raise ValueError('Invalid retrieval timestamp')
        if name=='australia':
            if not _valid_snapshot(value) or value.get('status') not in ('ok','partial','stale'):raise ValueError('Invalid forecast')
            sites=value['sites']
            from .mining_monitor import AUSTRALIA_SITES
            if len(sites)!=len(AUSTRALIA_SITES):raise ValueError('Incomplete national coverage')
            for site,expected in zip(sites,AUSTRALIA_SITES):
                if site.get('name')!=expected['name'] or site.get('lat')!=expected['lat'] or site.get('lon')!=expected['lon']:
                    raise ValueError('Unexpected national forecast location')
                if len(site['hours'])!=48:raise ValueError('Incomplete national forecast window')
                previous=None
                for hour in site['hours']:
                    timestamp=_timestamp(hour['time'])
                    if previous is not None and (timestamp-previous).total_seconds()!=3600:raise ValueError('Discontinuous national forecast')
                    previous=timestamp
                    if any(hour.get(key) is not None and not _finite(hour[key]) for key in ('rain_mm','wind_kmh','temp_c')):raise ValueError('Invalid cached forecast value')
        else:
            if _timestamp(value.get('generated_at')) is None:raise ValueError('Invalid catalogue generation')
            features=value.get('features')
            if not isinstance(features,list) or len(features)>MAX_FEATURES:raise ValueError('Invalid event cache')
            for item in features:
                if not isinstance(item,dict) or item.get('type')!='Feature' or item.get('geometry',{}).get('type')!='Point' or not _coordinate(item['geometry'].get('coordinates')) or not isinstance(item.get('properties'),dict):
                    raise ValueError('Invalid event geometry')
                if _timestamp(item['properties'].get('observed_at')) is None:raise ValueError('Invalid event observation')
        json.dumps(value,allow_nan=False)

    def status(self):
        with self.condition:
            result=copy.deepcopy(self.state);result.update(checking=self.checking,refresh_sources=copy.deepcopy(self.refresh_sources),error=self.storage_error,enabled=self.enabled,interval_seconds=self.interval_seconds,next_check_at=self.next_check_at,scheduler_alive=bool(self.scheduler and self.scheduler.is_alive()))
            timestamp=self.clock()
            for name in ('events','australia'):
                value=result[name];value['configured']=True
                fetched=_timestamp(value.get('fetched_at'))
                if fetched is None:
                    value['available']=False
                    value['status']='error' if value.get('error') else 'not_checked'
                    continue
                age=(timestamp-fetched).total_seconds();stale=not -300<=age<=(SOURCE_MAX_AGE_SECONDS if name=='events' else 3600)
                gaps=list(value.get('gaps',[]))
                if name=='events':
                    generated=_timestamp(value.get('generated_at'))
                    stale=stale or generated is None or not -300<=(timestamp-generated).total_seconds()<=SOURCE_MAX_AGE_SECONDS
                    for item in value.get('features',[]):
                        props=item['properties'];observed=_timestamp(props.get('observed_at'))
                        current=observed is not None and -300<=(timestamp-observed).total_seconds()<=168*3600
                        props['status']='current' if current and not stale and not value.get('error') else 'stale'
                    if stale:gaps.append('Catalogue generation or retrieval is stale; original event times retained.')
                else:
                    stale=stale or not _current_forecast_coverage(value,timestamp)
                    if stale:gaps.append('Retrieval is stale or current forecast frames are missing.')
                    gaps.append('Model initialization time is unavailable; forecast valid time is separate from observations.')
                value['available']=True
                if stale or value.get('error'):value['status']='stale'
                value['gaps']=list(dict.fromkeys(gaps));value['freshness_as_of']=_iso(timestamp)
            statuses=[result[k]['status'] for k in ('events','australia')]
            result['status']='checking' if self.checking else 'storage_error' if self.storage_error else 'ok' if all(s=='ok' for s in statuses) else 'partial' if any(s in ('ok','partial') for s in statuses) else 'stale' if 'stale' in statuses else 'error' if 'error' in statuses else 'not_checked'
            result['notice']='Cached real global earthquake context and Australian reference-point forecasts; not comprehensive live global intelligence or verified operational impact.'
            return result

    def refresh(self,events=True,australia=True):
        if type(events) is not bool or type(australia) is not bool or not (events or australia):raise ValueError('Select events and/or australia using boolean flags')
        with self.condition:
            if self.closed:raise ValueError('Global context is closed')
            selected={'events':events,'australia':australia}
            if self.checking and selected!=self.refresh_sources:
                raise ValueError('A different source refresh is already running; requested sources were not queued')
            if not self.checking:
                self.refresh_sources=selected;self.checking=True
                self.thread=threading.Thread(target=self._run,args=(events,australia),name='AtlasIQ-global-refresh',daemon=True)
                self.thread.start()
        return self.status()

    def _persist(self):
        raw=json.dumps(self.state,allow_nan=False).encode()
        if len(raw)>MAX_CACHE_BYTES:raise ValueError('Oversize global cache')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temporary=self.path.with_name(self.path.name+'.tmp')
        try:
            with temporary.open('wb') as output:output.write(raw);output.flush();os.fsync(output.fileno())
            temporary.replace(self.path)
        finally:temporary.unlink(missing_ok=True)

    def _run(self,events,australia):
        try:
            for name,enabled,fn in [('events',events,self.fetch_events_fn),('australia',australia,self.fetch_australia_fn)]:
                with self.condition:
                    if self.closed:return
                if not enabled:continue
                attempted=_iso(self.clock())
                try:
                    result=fn();self._validate(name,result)
                    if result.get('status') not in ('ok','partial','stale'):raise ValueError('Unusable source result')
                    result=copy.deepcopy(result)
                    if result.get('status')=='partial' and result.get('error'):
                        result['gaps']=list(result.get('gaps',[]))+[result['error']]
                    result.update(configured=True,available=True,last_attempt_at=attempted,last_success_at=attempted,error=None)
                    if name=='australia':result['count']=len(result['sites'])
                    failure=None
                except Exception:
                    result=None;failure='Latest '+name+' refresh failed; no new current coverage established.'
                with self.condition:
                    if result is not None:self.state[name]=result
                    else:self.state[name].update(last_attempt_at=attempted,error=failure)
                    try:self._persist();self.storage_error=None
                    except (OSError,ValueError,TypeError):self.storage_error='Global context cache could not be saved; latest data may not survive restart.'
        finally:
            with self.condition:self.checking=False;self.refresh_sources=None;self.condition.notify_all()

    def start(self,interval_seconds=900):
        """Explicit backend scheduler; never enabled by a status read or restart."""
        if type(interval_seconds) not in (int,float) or not math.isfinite(interval_seconds) or not 60<=interval_seconds<=86400:
            raise ValueError('Refresh interval must be finite from 60 through 86400 seconds')
        with self.condition:
            if self.closed:raise ValueError('Global context is closed')
            self.interval_seconds=interval_seconds;self.enabled=True
            if self.scheduler is None or not self.scheduler.is_alive():
                self.scheduler=threading.Thread(target=self._schedule,name='AtlasIQ-global-scheduler',daemon=True)
                self.scheduler.start()
        return self.status()

    def _schedule(self):
        while True:
            with self.condition:
                if self.closed:return
            try:self.refresh()
            except ValueError:
                # An explicit refresh of different sources can own the single
                # flight. Skip this cycle, then wait; do not kill the scheduler.
                with self.condition:
                    if self.closed:return
            with self.condition:
                if self.closed:return
                self.next_check_at=_iso(self.clock()+timedelta(seconds=self.interval_seconds))
                if self.condition.wait_for(lambda:self.closed,timeout=self.interval_seconds):return

    def close(self):
        with self.condition:
            self.closed=True;self.enabled=False;self.next_check_at=None;thread=self.thread;scheduler=self.scheduler
            self.condition.notify_all()
        if scheduler and scheduler is not threading.current_thread():scheduler.join(timeout=1)
        if thread and thread is not threading.current_thread():thread.join(timeout=21)
