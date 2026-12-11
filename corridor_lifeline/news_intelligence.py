"""GDELT Events 2.0 export locations, not article headlines or verified incidents.

Column order follows the official GDELT Event Codebook V2.0 (2015-02-19):
https://data.gdeltproject.org/documentation/GDELT-Event_Codebook-V2.0.pdf
DATEADDED is database ingestion UTC; event dates are date-only. Geocodes can
be administrative centroids. No source articles are downloaded by this module.
"""
import copy
from datetime import datetime,timezone,timedelta
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
import zipfile

MANIFEST_URL='https://data.gdeltproject.org/gdeltv2/lastupdate.txt'
CODEBOOK_URL='https://data.gdeltproject.org/documentation/GDELT-Event_Codebook-V2.0.pdf'
MAX_DOWNLOAD_BYTES=2_000_000
MAX_DECOMPRESSED_BYTES=8_000_000
MAX_CACHE_BYTES=3_000_000
MAX_ROWS=3000
MAX_FEATURES=500
# Exact 61-column Events 2.0 layout, zero-based indices (not Mentions/GKG).
COLUMNS=('GLOBALEVENTID','SQLDATE','MonthYear','Year','FractionDate',
 'Actor1Code','Actor1Name','Actor1CountryCode','Actor1KnownGroupCode','Actor1EthnicCode','Actor1Religion1Code','Actor1Religion2Code','Actor1Type1Code','Actor1Type2Code','Actor1Type3Code',
 'Actor2Code','Actor2Name','Actor2CountryCode','Actor2KnownGroupCode','Actor2EthnicCode','Actor2Religion1Code','Actor2Religion2Code','Actor2Type1Code','Actor2Type2Code','Actor2Type3Code',
 'IsRootEvent','EventCode','EventBaseCode','EventRootCode','QuadClass','GoldsteinScale','NumMentions','NumSources','NumArticles','AvgTone',
 'Actor1Geo_Type','Actor1Geo_FullName','Actor1Geo_CountryCode','Actor1Geo_ADM1Code','Actor1Geo_ADM2Code','Actor1Geo_Lat','Actor1Geo_Long','Actor1Geo_FeatureID',
 'Actor2Geo_Type','Actor2Geo_FullName','Actor2Geo_CountryCode','Actor2Geo_ADM1Code','Actor2Geo_ADM2Code','Actor2Geo_Lat','Actor2Geo_Long','Actor2Geo_FeatureID',
 'ActionGeo_Type','ActionGeo_FullName','ActionGeo_CountryCode','ActionGeo_ADM1Code','ActionGeo_ADM2Code','ActionGeo_Lat','ActionGeo_Long','ActionGeo_FeatureID','DATEADDED','SOURCEURL')
INDEX={name:index for index,name in enumerate(COLUMNS)}

def utcnow():return datetime.now(timezone.utc)
def iso(value):return value.astimezone(timezone.utc).isoformat()
def timestamp(value):
 try:
  dt=datetime.fromisoformat(value.replace('Z','+00:00'));return dt if dt.tzinfo else None
 except (ValueError,TypeError,AttributeError):return None

def batch_time(value):
 if not isinstance(value,str) or not re.fullmatch(r'[0-9]{14}',value):raise ValueError('Invalid batch timestamp')
 return datetime.strptime(value,'%Y%m%d%H%M%S').replace(tzinfo=timezone.utc)

def safe_article(value):
 if not isinstance(value,str) or not 1<=len(value)<=2000 or any(ord(c)<32 for c in value):return None
 try:
  parsed=urlsplit(value)
  if parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None,80,443):return None
  return value
 except ValueError:return None

def valid_point(geometry):
 if not isinstance(geometry,dict) or geometry.get('type')!='Point':return False
 coords=geometry.get('coordinates')
 return isinstance(coords,list) and len(coords)==2 and all(type(x) in (float,int) and math.isfinite(x) for x in coords) and -180<=coords[0]<=180 and -90<=coords[1]<=90

def parse_manifest(raw,now=None):
 if not isinstance(raw,bytes) or len(raw)>16384:raise ValueError('Invalid manifest size')
 entries=[]
 for line in raw.decode('ascii').splitlines():
  parts=line.split()
  if len(parts)!=3:raise ValueError('Invalid manifest record')
  size,digest,url=parts
  match=re.fullmatch(r'https?://data\.gdeltproject\.org/gdeltv2/([0-9]{14})\.export\.CSV\.zip',url)
  if not match:continue
  if not size.isdigit() or not 1<=int(size)<=MAX_DOWNLOAD_BYTES or not re.fullmatch(r'[0-9a-fA-F]{32}',digest):raise ValueError('Invalid export integrity record')
  stamp=match.group(1);when=batch_time(stamp)
  if (when-(now or utcnow())).total_seconds()>300:raise ValueError('Future export batch')
  entries.append({'url':'https://data.gdeltproject.org/gdeltv2/'+stamp+'.export.CSV.zip','size':int(size),'md5':digest.lower(),'batch_stamp':stamp,'batch_at':iso(when)})
 if len(entries)!=1:raise ValueError('Expected one Events export')
 return entries[0]

class FixedRedirect(HTTPRedirectHandler):
 def redirect_request(self,req,fp,code,msg,headers,newurl):
  if newurl!=MANIFEST_URL and not re.fullmatch(r'https://data\.gdeltproject\.org/gdeltv2/[0-9]{14}\.export\.CSV\.zip',newurl):raise ValueError('Unapproved source redirect')
  return super().redirect_request(req,fp,code,msg,headers,newurl)

def download(url,limit):
 if url!=MANIFEST_URL and not re.fullmatch(r'https://data\.gdeltproject\.org/gdeltv2/[0-9]{14}\.export\.CSV\.zip',url):raise ValueError('Unapproved source URL')
 request=Request(url,headers={'User-Agent':'AtlasIQ-news-event-evaluation/1.0','Accept-Encoding':'identity'})
 with build_opener(FixedRedirect()).open(request,timeout=10) as response:raw=response.read(limit+1)
 if len(raw)>limit:raise ValueError('Source response exceeded byte bound')
 return raw

def parse_export(raw,manifest,now=None):
 now=now or utcnow()
 if not isinstance(raw,bytes) or len(raw)!=manifest['size'] or len(raw)>MAX_DOWNLOAD_BYTES or hashlib.md5(raw).hexdigest()!=manifest['md5']:raise ValueError('Export integrity mismatch')
 with zipfile.ZipFile(io.BytesIO(raw)) as archive:
  members=archive.infolist();expected=manifest['batch_stamp']+'.export.CSV'
  if len(members)!=1 or members[0].filename!=expected or members[0].is_dir() or members[0].flag_bits&1 or members[0].compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED) or members[0].file_size>MAX_DECOMPRESSED_BYTES:raise ValueError('Invalid archive member or size')
  with archive.open(members[0]) as source:decoded=source.read(MAX_DECOMPRESSED_BYTES+1)
 if len(decoded)>MAX_DECOMPRESSED_BYTES:raise ValueError('Decoded export exceeded byte bound')
 stream=io.StringIO(decoded.decode('utf-8'));features=[];invalid=0;missing_geo=0;bad_url=0;duplicate=0;omitted=0;rows=0;seen=set();truncated=False
 for line in stream:
  if rows>=MAX_ROWS:truncated=True;break
  rows+=1;values=line.rstrip('\r\n').split('\t')
  if len(values)!=len(COLUMNS):invalid+=1;continue
  try:
   key=values[0]
   if not re.fullmatch(r'[0-9]{1,24}',key):raise ValueError('Invalid event ID')
   if key in seen:duplicate+=1;continue
   event_date=datetime.strptime(values[1],'%Y%m%d').date().isoformat()
   ingested=batch_time(values[59])
   if (ingested-now).total_seconds()>300:raise ValueError('Future ingestion timestamp')
   if not re.fullmatch(r'[0-9]{1,4}',values[26]):raise ValueError('Invalid CAMEO code')
   if values[51] not in ('1','2','3','4','5') or not values[56] or not values[57]:missing_geo+=1;continue
   lat,lon=float(values[56]),float(values[57]);geometry={'type':'Point','coordinates':[lon,lat]}
   if not valid_point(geometry):raise ValueError('Invalid ActionGeo coordinate')
   article=safe_article(values[60])
   if article is None:bad_url+=1;continue
   seen.add(key)
   if len(features)>=MAX_FEATURES:omitted+=1;continue
   location=values[52][:300] or 'Unspecified ActionGeo location';code=values[26]
   properties={'id':'gdelt:'+key,'layer':'news','name':'Machine-coded event '+code+' · '+location,
    'source':'GDELT Project · Events 2.0','source_id':'gdelt-events','source_url':article,'event_url':article,
    'export_url':manifest['url'],'manifest_url':MANIFEST_URL,'batch_stamp':manifest['batch_stamp'],'batch_at':manifest['batch_at'],
    'event_id':key,'event_code':code,'event_date':event_date,'event_date_raw':values[1],
    'ingested_at':iso(ingested),'observed_at':None,'retrieved_at':iso(now),'simulated':False,'status':'current',
    'geometry_role':'machine_coded_news_location','geocode_type':int(values[51]),'location_name':location,'country_code':values[53][:10],
    'actor1':values[6][:120] or None,'actor2':values[16][:120] or None,'temporal_state':'machine_coded_report_unconfirmed',
    'attribution':'GDELT Project','terms_url':'https://gdeltproject.org/about.html',
    'date_basis':'SQLDATE is a coded event date without an observed time; DATEADDED is GDELT ingestion UTC, not observation/publication time.',
    'notice':'Machine-coded news event/geocode; may be an administrative centroid, historical reference or extraction error. Title is a code/location label, not an article headline. No verified incident or operational impact.'}
   features.append({'type':'Feature','id':'gdelt:'+key,'geometry':geometry,'properties':properties})
  except (ValueError,TypeError,OverflowError):invalid+=1
 if rows and invalid==rows:raise ValueError('No structurally valid Events rows')
 gaps=['One bounded latest export batch only; not comprehensive news or verified live incident coverage.','Original article links are references only; article content has not been fetched or validated.']
 for count,label in [(invalid,'invalid/schema rows'),(missing_geo,'rows without supported ActionGeo geocodes'),(bad_url,'rows without safe article references'),(duplicate,'duplicate event IDs'),(omitted,'geocoded rows beyond the 500-feature cap')]:
  if count:gaps.append(str(count)+' '+label+' omitted.')
 if truncated:gaps.append('3000-row processing bound reached; remaining rows not inspected.')
 return {'status':'partial' if invalid or omitted or truncated or bad_url else 'ok','source_id':'gdelt-events','source_url':MANIFEST_URL,'features':features,
  'retrieved_at':iso(now),'batch_at':manifest['batch_at'],'batch_stamp':manifest['batch_stamp'],'export_url':manifest['url'],
  'md5':manifest['md5'],'integrity_notice':'Manifest size and MD5 checked for download integrity; MD5 is not a security/authenticity proof.',
  'rows_inspected':rows,'invalid_rows':invalid,'missing_geocode_rows':missing_geo,'unsafe_source_rows':bad_url,'duplicate_rows':duplicate,
  'omitted_geocoded_rows':omitted,'row_bound_reached':truncated,'count':len(features),'gaps':gaps,'error':None,'codebook_url':CODEBOOK_URL,'schema_columns':61}

def fetch_news():
 manifest=parse_manifest(download(MANIFEST_URL,16384))
 return parse_export(download(manifest['url'],MAX_DOWNLOAD_BYTES),manifest)

class NewsIntelligence:
 def __init__(self,path,fetch_fn=None,clock=None):
  self.path=Path(path);self.fetch_fn=fetch_fn or fetch_news;self.clock=clock or utcnow
  self.condition=threading.Condition();self.checking=False;self.closed=False;self.enabled=False;self.thread=None;self.scheduler=None
  self.interval_seconds=900;self.next_check_at=None;self.storage_error=None
  self.state={'status':'not_checked','features':[],'retrieved_at':None,'batch_at':None,'error':None,'gaps':['No cached news-event export; explicit refresh required.']}
  try:
   with self.path.open('rb') as source:raw=source.read(MAX_CACHE_BYTES+1)
   if len(raw)>MAX_CACHE_BYTES:raise ValueError('Oversize cache')
   candidate=json.loads(raw,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite JSON')));self._validate(candidate);self.state=candidate
  except FileNotFoundError:pass
  except (OSError,ValueError,TypeError,KeyError):self.storage_error='Saved news-event cache unavailable; no current coverage established.'
 def _validate(self,result):
  if not isinstance(result,dict) or result.get('status') not in ('ok','partial','error','stale','not_checked') or not isinstance(result.get('features'),list) or len(result['features'])>MAX_FEATURES:raise ValueError('Invalid news cache')
  if (result['features'] or result['status'] in ('ok','partial','stale')) and (timestamp(result.get('retrieved_at')) is None or timestamp(result.get('batch_at')) is None):raise ValueError('Missing source time')
  gaps=result.get('gaps',[])
  if not isinstance(gaps,list) or len(gaps)>30 or any(not isinstance(g,str) or len(g)>2000 for g in gaps):raise ValueError('Invalid gaps')
  for feature in result['features']:
   if not isinstance(feature,dict) or feature.get('type')!='Feature' or not valid_point(feature.get('geometry')) or not isinstance(feature.get('properties'),dict) or feature['properties'].get('layer')!='news':raise ValueError('Invalid news geometry')
  if len(json.dumps(result,allow_nan=False).encode())>MAX_CACHE_BYTES:raise ValueError('Oversize news cache')
 def status(self):
  with self.condition:
   value=copy.deepcopy(self.state);now=self.clock();retrieved=timestamp(value.get('retrieved_at'));batch=timestamp(value.get('batch_at'))
   stale=retrieved is not None and (value.get('error') is not None or not -300<=(now-retrieved).total_seconds()<=3600 or batch is None or not -300<=(now-batch).total_seconds()<=3600)
   if stale:value['status']='stale'
   for feature in value['features']:feature['properties']['status']='stale' if stale else 'current'
   source={k:v for k,v in value.items() if k!='features'};source.update(id='gdelt-events',source='GDELT Project · Events 2.0',configured=True,available=retrieved is not None)
   layer={'id':'news','name':'Machine-coded news-event locations','configured':True,'available':retrieved is not None,'status':value['status'],
    'count':len(value['features']),'source':'GDELT Project','coverage':'One bounded latest 15-minute Events export; ActionGeo centroids, not precise confirmed incident positions.','gaps':value.get('gaps',[]),'notice':'Machine-coded reports, not verified incidents or article headlines.'}
   return {'status':'checking' if self.checking else 'storage_error' if self.storage_error else value['status'],'checking':self.checking,'enabled':self.enabled,
    'scheduler_alive':bool(self.scheduler and self.scheduler.is_alive()),'interval_seconds':self.interval_seconds,'next_check_at':self.next_check_at,
    'fetched_at':value.get('retrieved_at'),'error':self.storage_error or value.get('error'),'features':value['features'],'layers':[layer],'sources':[source]}
 def refresh(self):
  with self.condition:
   if self.closed:raise ValueError('News cache is closed')
   if not self.checking:self.checking=True;self.thread=threading.Thread(target=self._run,name='AtlasIQ-news-refresh',daemon=True);self.thread.start()
  return self.status()
 def _persist(self):
  self._validate(self.state);self.path.parent.mkdir(parents=True,exist_ok=True);temporary=self.path.with_name(self.path.name+'.tmp')
  try:
   with temporary.open('w') as output:json.dump(self.state,output,allow_nan=False);output.flush();os.fsync(output.fileno())
   temporary.replace(self.path)
  finally:temporary.unlink(missing_ok=True)
 def _run(self):
  try:
   try:
    result=self.fetch_fn();self._validate(result)
    if result['status'] not in ('ok','partial'):raise ValueError('No usable export')
    result=copy.deepcopy(result);failure=None
   except Exception:result=None;failure='Latest GDELT export could not be retrieved, verified or parsed; no new current coverage established.'
   with self.condition:
    if result is not None:self.state=result
    else:self.state.update(error=failure,status='stale' if self.state.get('retrieved_at') else 'error')
    try:self._persist();self.storage_error=None
    except (OSError,ValueError,TypeError):self.storage_error='News-event cache could not be saved; latest data may not survive restart.'
  finally:
   with self.condition:self.checking=False;self.condition.notify_all()
 def start(self,interval_seconds=900):
  if type(interval_seconds) not in (int,float) or not math.isfinite(interval_seconds) or not 60<=interval_seconds<=86400:raise ValueError('News interval must be from 60 through 86400 seconds')
  with self.condition:
   if self.closed:raise ValueError('News cache is closed')
   self.enabled=True;self.interval_seconds=interval_seconds
   if not self.scheduler or not self.scheduler.is_alive():self.scheduler=threading.Thread(target=self._schedule,name='AtlasIQ-news-scheduler',daemon=True);self.scheduler.start()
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
  with self.condition:self.closed=True;self.enabled=False;self.next_check_at=None;scheduler=self.scheduler;thread=self.thread;self.condition.notify_all()
  if scheduler and scheduler is not threading.current_thread():scheduler.join(timeout=1)
  if thread and thread is not threading.current_thread():thread.join(timeout=21)
