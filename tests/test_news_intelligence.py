from datetime import datetime,timezone,timedelta
import hashlib
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import Mock,patch
import zipfile
from corridor_lifeline import news_intelligence as ni

STAMP='20261211084500'
def row(key='100'):
 values=['']*61
 for name,value in {'GLOBALEVENTID':key,'SQLDATE':'20251211','Actor1Name':'ACTOR ONE','Actor2Name':'ACTOR TWO','EventCode':'060','ActionGeo_Type':'3','ActionGeo_FullName':'Luanda, Angola','ActionGeo_CountryCode':'AO','ActionGeo_Lat':'-8.83833','ActionGeo_Long':'13.2344','DATEADDED':STAMP,'SOURCEURL':'https://example.test/article'}.items():values[ni.INDEX[name]]=value
 return values

def bundle(rows,member=STAMP+'.export.CSV',extra=False):
 out=io.BytesIO()
 with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
  z.writestr(member,'\n'.join('\t'.join(r) for r in rows))
  if extra:z.writestr('extra.txt','extra')
 raw=out.getvalue();manifest={'size':len(raw),'md5':hashlib.md5(raw).hexdigest(),'url':'https://data.gdeltproject.org/gdeltv2/'+STAMP+'.export.CSV.zip','batch_stamp':STAMP,'batch_at':'2026-12-11T08:45:00+00:00'}
 return raw,manifest

class NewsTests(unittest.TestCase):
 def setUp(self):self.now=datetime(2026,12,11,9,tzinfo=timezone.utc)
 def parse(self,rows):return ni.parse_export(*bundle(rows),now=self.now)
 def test_official_column_positions_and_dates_not_observed_or_headline(self):
  self.assertEqual(len(ni.COLUMNS),61);self.assertEqual([ni.INDEX[k] for k in ('ActionGeo_Lat','ActionGeo_Long','DATEADDED','SOURCEURL')],[56,57,59,60])
  parsed=self.parse([row()]);f=parsed['features'][0];p=f['properties']
  self.assertEqual(f['geometry']['coordinates'],[13.2344,-8.83833]);self.assertEqual(p['geometry_role'],'machine_coded_news_location')
  self.assertEqual(p['event_date'],'2025-12-11');self.assertEqual(p['ingested_at'],'2026-12-11T08:45:00+00:00');self.assertIsNone(p['observed_at'])
  self.assertEqual(p['name'],'Machine-coded event 060 · Luanda, Angola');self.assertEqual(p['source_url'],'https://example.test/article')
 def test_manifest_whitelist_size_digest_and_no_gkg_or_mentions(self):
  raw,record=bundle([row()]);manifest=f'{len(raw)} {record["md5"]} http://data.gdeltproject.org/gdeltv2/{STAMP}.export.CSV.zip\n7 {"0"*32} http://data.gdeltproject.org/gdeltv2/{STAMP}.mentions.CSV.zip\n'.encode()
  self.assertEqual(ni.parse_manifest(manifest,self.now),record)
  for payload in [manifest.replace(b'data.gdeltproject.org',b'evil.test'),manifest+manifest,manifest.replace(record['md5'].encode(),b'NOTMD5'),b'x'*16385]:
   with self.assertRaises(ValueError):ni.parse_manifest(payload,self.now)
 def test_integrity_archive_member_traversal_count_and_decode_bounds(self):
  raw,m=bundle([row()])
  with self.assertRaises(ValueError):ni.parse_export(raw+b'x',m,self.now)
  with self.assertRaises(ValueError):ni.parse_export(raw,dict(m,md5='0'*32),self.now)
  for name,extra in [('../'+STAMP+'.export.CSV',False),(STAMP+'.export.CSV',True),('wrong.csv',False)]:
   bad,meta=bundle([row()],name,extra)
   with self.assertRaises(ValueError):ni.parse_export(bad,meta,self.now)
  with patch.object(ni,'MAX_DECOMPRESSED_BYTES',10),self.assertRaises(ValueError):ni.parse_export(raw,m,self.now)
 def test_strict_61_columns_invalid_geo_missing_geo_and_urls(self):
  malformed=row('1')+['extra'];bad=row('2');bad[56]='NaN';missing=row('3');missing[51]='0';unsafe=row('4');unsafe[60]='javascript:alert(1)'
  parsed=self.parse([row(),malformed,bad,missing,unsafe]);self.assertEqual(parsed['count'],1);self.assertEqual(parsed['invalid_rows'],2);self.assertEqual(parsed['missing_geocode_rows'],1);self.assertEqual(parsed['unsafe_source_rows'],1)
  with self.assertRaises(ValueError):self.parse([malformed])
  for value in ('https://u:secret@example.test/x','file:///tmp/a','https://example.test/\nfoo'):self.assertIsNone(ni.safe_article(value))
  self.assertEqual(ni.safe_article('http://example.test/source'),'http://example.test/source')
 def test_bounds_and_deduplication(self):
  duplicate=self.parse([row(),row()]);self.assertEqual(duplicate['count'],1);self.assertEqual(duplicate['duplicate_rows'],1)
  parsed=self.parse([row(str(i)) for i in range(501)]);self.assertEqual(parsed['count'],500);self.assertEqual(parsed['omitted_geocoded_rows'],1)
  with patch.object(ni,'MAX_ROWS',2):bounded=self.parse([row(str(i)) for i in range(3)])
  self.assertEqual(bounded['rows_inspected'],2);self.assertTrue(bounded['row_bound_reached'])
 def test_cached_reads_restart_failed_refresh_retention_and_stale_empty(self):
  with tempfile.TemporaryDirectory() as tmp,patch.object(socket.socket,'connect',side_effect=AssertionError('Offline tests')):
   path=Path(tmp)/'news.json';calls=[]
   def fetch():calls.append(1);return self.parse([row()])
   collector=ni.NewsIntelligence(path,fetch_fn=fetch,clock=lambda:self.now)
   self.assertEqual(collector.status()['status'],'not_checked');self.assertEqual(calls,[]);collector.refresh()
   with collector.condition:self.assertTrue(collector.condition.wait_for(lambda:not collector.checking,timeout=2))
   original=collector.status();collector.close();restored=ni.NewsIntelligence(path,fetch_fn=lambda:(_ for _ in ()).throw(OSError('secret transport')),clock=lambda:self.now)
   self.assertFalse(restored.status()['enabled']);self.assertEqual(restored.status()['features'],original['features']);restored.refresh()
   with restored.condition:self.assertTrue(restored.condition.wait_for(lambda:not restored.checking,timeout=2))
   status=restored.status();self.assertEqual(status['status'],'stale');self.assertEqual(status['features'][0]['properties']['retrieved_at'],original['features'][0]['properties']['retrieved_at']);self.assertNotIn('secret transport',json.dumps(status));restored.close()
   empty=self.parse([]);c=ni.NewsIntelligence(Path(tmp)/'empty.json',fetch_fn=lambda:empty,clock=lambda:self.now);c.refresh()
   with c.condition:self.assertTrue(c.condition.wait_for(lambda:not c.checking,timeout=2))
   self.now+=timedelta(days=1);self.assertEqual(c.status()['status'],'stale');c.close()
 def test_download_only_manifest_and_export_never_article(self):
  raw,m=bundle([row()]);manifest=f'{len(raw)} {m["md5"]} {m["url"]}\n'.encode();opener=Mock();opener.open.side_effect=[io.BytesIO(manifest),io.BytesIO(raw)]
  with patch.object(ni,'build_opener',return_value=opener),patch.object(ni,'utcnow',return_value=self.now):parsed=ni.fetch_news()
  self.assertEqual(parsed['count'],1);self.assertEqual(opener.open.call_count,2)
  self.assertEqual([c.args[0].full_url for c in opener.open.call_args_list],[ni.MANIFEST_URL,m['url']]);self.assertTrue(all(c.kwargs['timeout']==10 for c in opener.open.call_args_list))
  with self.assertRaises(ValueError):ni.download('https://example.test/article',100)
 def test_scheduler_singleflight_and_storage_failure(self):
  with tempfile.TemporaryDirectory() as tmp:
   calls=[];c=ni.NewsIntelligence(Path(tmp)/'news.json',fetch_fn=lambda:(calls.append(1) or self.parse([row()])),clock=lambda:self.now)
   c.start(60)
   with c.condition:self.assertTrue(c.condition.wait_for(lambda:bool(calls) and not c.checking,timeout=2))
   self.assertTrue(c.status()['scheduler_alive']);c.close();self.assertFalse(c.status()['scheduler_alive']);self.assertEqual(calls,[1])
   c=ni.NewsIntelligence(Path(tmp)/'other.json',fetch_fn=lambda:self.parse([row()]),clock=lambda:self.now)
   with patch.object(c,'_persist',side_effect=OSError('secret disk')):
    c.refresh()
    with c.condition:self.assertTrue(c.condition.wait_for(lambda:not c.checking,timeout=2))
   self.assertEqual(c.status()['status'],'storage_error');self.assertNotIn('secret disk',json.dumps(c.status()));c.close()
