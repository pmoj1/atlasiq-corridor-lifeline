import copy
from datetime import datetime,timezone,timedelta
import gzip
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch,Mock
from corridor_lifeline import hazard_intelligence as hi

RING=[[140,-36],[141,-36],[141,-35],[140,-36]]
def polygon():return {'type':'Polygon','coordinates':[copy.deepcopy(RING)]}
def gdacs():return {'type':'FeatureCollection','features':[{'type':'Feature','geometry':polygon(),'properties':{'eventtype':'TC','eventid':100,'episodeid':2,'Class':'Poly_Green','polygonlabel':'60 km/h','fromdate':'2020-01-01T00:00:00','todate':'2020-01-02T00:00:00','iscurrent':'true'}}]}
def vic():return {'type':'FeatureCollection','properties':{'lastUpdated':'2026-12-10T06:00:00Z'},'features':[
 {'type':'Feature','geometry':{'type':'GeometryCollection','geometries':[{'type':'Point','coordinates':[140,-36]},polygon()]},'properties':{'feedType':'warning','id':'43983','cap':{'event':'Grass Fire','contact':'private@example.test'},'action':'Threat Is Reduced','updated':'2026-12-10T06:00:00Z','webBody':'<script>private</script>'}},
 {'type':'Feature','geometry':polygon(),'properties':{'feedType':'incident','id':'1','category1':'Planned Burn','cap':{'event':'Fire'}}}]}

class HazardTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.now=datetime(2026,12,10,6,5,tzinfo=timezone.utc);self.caches=[]
  self.net=patch.object(socket.socket,'connect',side_effect=AssertionError('Offline tests'));self.net.start()
 def tearDown(self):
  for c in self.caches:c.close()
  self.net.stop();self.tmp.cleanup()
 def cache(self,fn=None):
  c=hi.HazardIntelligence(Path(self.tmp.name)/'hazards.json',fetch_fn=fn or (lambda:{'sources':[hi.parse_feed(vic(),'vic',self.now),hi.parse_feed(gdacs(),'gdacs-tc',self.now)]}),clock=lambda:self.now);self.caches.append(c);return c
 def wait(self,c):
  with c.condition:self.assertTrue(c.condition.wait_for(lambda:not c.checking,timeout=3))
 def test_geometry_preserves_holes_dateline_rejects_invalid_limits(self):
  geometry={'type':'Polygon','coordinates':[[[179,0],[-179,0],[-179,2],[179,0]],[[179.2,.2],[179.3,.2],[179.3,.3],[179.2,.2]]]}
  self.assertEqual(hi.polygons(geometry),[geometry]);self.assertEqual(hi.polygons({'type':'Point','coordinates':[0,0]}),[])
  for coords in ([[[0,0],[1,0],[1,1],[0,1]]],[[[0,0],[float('nan'),0],[1,1],[0,0]]],[[[0,0],[181,0],[1,1],[0,0]]],[[[0,0],[0,0],[0,0],[0,0]]]):
   with self.assertRaises(ValueError):hi.polygons({'type':'Polygon','coordinates':coords})
  nested=polygon()
  for _ in range(6):nested={'type':'GeometryCollection','geometries':[nested]}
  with self.assertRaises(ValueError):hi.polygons(nested)
 def test_vic_warning_only_no_planned_burn_no_contact_or_html(self):
  parsed=hi.parse_feed(vic(),'vic',self.now);self.assertEqual(parsed['count'],1);self.assertEqual(parsed['excluded_count'],1)
  props=parsed['features'][0]['properties'];self.assertEqual(props['layer'],'fires');self.assertEqual(props['provider_action'],'Threat Is Reduced');self.assertEqual(props['geometry_role'],'official_warning_area');self.assertIsNone(props['observed_at'])
  self.assertNotIn('private',json.dumps(parsed));self.assertIn('written permission',props['licence_notice'])
 def test_cyclone_model_role_dates_not_active_or_observation(self):
  parsed=hi.parse_feed(gdacs(),'gdacs-tc',self.now);p=parsed['features'][0]['properties']
  self.assertEqual(p['geometry_role'],'modelled_wind_band');self.assertEqual(p['temporal_state'],'unknown');self.assertIsNone(p['observed_at']);self.assertEqual(p['provider_iscurrent'],'true')
  altered=gdacs();altered['features'][0]['properties']['Class']='Poly_Cones';self.assertEqual(hi.parse_feed(altered,'gdacs-tc',self.now)['features'][0]['properties']['geometry_role'],'forecast_uncertainty_cone')
  altered['features'][0]['properties'].update(fromdate='2020-01-01T00:00:00Z',todate='2020-01-02T00:00:00Z');self.assertEqual(hi.parse_feed(altered,'gdacs-tc',self.now)['features'][0]['properties']['temporal_state'],'historical')
 def test_cached_get_restart_singleflight_and_source_failure_retains(self):
  c=self.cache();self.assertEqual(c.status()['status'],'not_checked');c.refresh();self.wait(c);original=c.status();self.assertEqual(len(original['features']),2)
  c.close();restored=self.cache();self.assertFalse(restored.status()['enabled']);self.assertEqual(restored.status()['features'],original['features'])
  def failed():raise OSError('private error')
  restored.fetch_fn=failed;restored.refresh();self.wait(restored);after=restored.status();self.assertEqual(len(after['features']),2);self.assertTrue(all(f['properties']['status']=='stale' for f in after['features']));self.assertNotIn('private error',json.dumps(after))
 def test_stale_empty_source_does_not_become_current_empty(self):
  empty=hi.parse_feed({'type':'FeatureCollection','features':[]},'gdacs-wf',self.now)
  c=self.cache(lambda:{'sources':[empty]});c.refresh();self.wait(c);self.now+=timedelta(days=2)
  status=c.status();self.assertEqual(status['sources'][0]['status'],'stale');self.assertEqual(status['status'],'stale');self.assertEqual(next(l for l in status['layers'] if l['id']=='fires')['status'],'stale')
 def test_partial_source_failure_retains_only_failed_source_original_times(self):
  c=self.cache();c.refresh();self.wait(c);before=c.status()
  bad={'id':'gdacs-tc','status':'error','features':[],'error':'Source unavailable','gaps':[]}
  c.fetch_fn=lambda:{'sources':[hi.parse_feed(vic(),'vic',self.now),bad]};c.refresh();self.wait(c)
  result=c.status();tc=next(s for s in result['sources'] if s['id']=='gdacs-tc');self.assertEqual(tc['status'],'stale');self.assertEqual(tc['retrieved_at'],next(s for s in before['sources'] if s['id']=='gdacs-tc')['retrieved_at'])
 def test_gzip_bounds_source_allowlist_and_timeout(self):
  opener=Mock();opener.open.return_value=io.BytesIO(gzip.compress(json.dumps(vic()).encode()))
  with patch.object(hi,'build_opener',return_value=opener):self.assertEqual(hi.read_json(hi.VIC_URL)['type'],'FeatureCollection')
  self.assertEqual(opener.open.call_args.kwargs['timeout'],8)
  opener.open.return_value=io.BytesIO(gzip.compress(b'x'*(hi.MAX_BYTES+1)))
  with patch.object(hi,'build_opener',return_value=opener),self.assertRaises(ValueError):hi.read_json(hi.VIC_URL)
  for url in ('https://evil.test/x','http://www.gdacs.org/xml/gdacsTC.geojson','https://www.gdacs.org/gdacsapi/api/polygons/getgeometry?eventtype=FL&eventid=1&episodeid=2&url=http://evil.test'):
   with self.assertRaises(ValueError):hi.read_json(url)
 def test_explicit_scheduler_and_storage_failure(self):
  calls=[];c=self.cache(lambda:(calls.append(1) or {'sources':[hi.parse_feed(vic(),'vic',self.now)]}))
  c.start(60)
  with c.condition:self.assertTrue(c.condition.wait_for(lambda:bool(calls) and not c.checking,timeout=3))
  self.assertTrue(c.status()['scheduler_alive']);c.close();self.assertFalse(c.status()['scheduler_alive']);self.assertEqual(calls,[1])
  c2=hi.HazardIntelligence(Path(self.tmp.name)/'other.json',fetch_fn=lambda:{'sources':[hi.parse_feed(vic(),'vic',self.now)]});self.caches.append(c2)
  with patch.object(c2,'_persist',side_effect=OSError('disk private')):c2.refresh();self.wait(c2)
  self.assertEqual(c2.status()['status'],'storage_error');self.assertNotIn('disk private',json.dumps(c2.status()))
 def test_default_fetch_one_real_flood_geometry_query_not_centroid_buffer(self):
  point={'type':'FeatureCollection','features':[{'type':'Feature','geometry':{'type':'Point','coordinates':[0,0]},'properties':{'eventtype':'FL','eventid':9999,'episodeid':7,'Class':'Point_Centroid'}}]}
  area=copy.deepcopy(point);area['features'][0]['geometry']=polygon();area['features'][0]['properties']['Class']='Poly_Affected'
  calls=[]
  def source(url):
   calls.append(url)
   if '/polygons/getgeometry?' in url:return area
   if 'gdacsFL' in url:return point
   if 'gdacsTC' in url:return gdacs()
   if 'gdacsWF' in url:return {'type':'FeatureCollection','features':[]}
   return vic()
  with patch.object(hi,'read_json',side_effect=source):result=hi.fetch_hazards()
  queries=[url for url in calls if '/polygons/getgeometry?' in url];self.assertEqual(len(queries),1);self.assertIn('eventid=9999&episodeid=7',queries[0])
  flood=next(s for s in result['sources'] if s['id']=='gdacs-fl');self.assertEqual(flood['count'],1)
  self.assertEqual(flood['features'][0]['properties']['geometry_role'],'reported_affected_area')
  self.assertEqual(flood['features'][0]['properties']['source_url'],queries[0]);self.assertEqual(flood['features'][0]['geometry'],polygon())
 def test_flood_geometry_request_failure_retains_prior_but_success_empty_clears(self):
  point={'type':'FeatureCollection','features':[{'type':'Feature','geometry':{'type':'Point','coordinates':[0,0]},'properties':{'eventtype':'FL','eventid':9999,'episodeid':7,'Class':'Point_Centroid'}}]}
  area=copy.deepcopy(point);area['features'][0]['geometry']=polygon();area['features'][0]['properties']['Class']='Poly_Affected'
  original=hi.parse_feed(area,'gdacs-fl',self.now)
  c=self.cache(lambda:{'sources':[original]});c.refresh();self.wait(c);before=c.status()
  def failed_geometry(url):
   if '/polygons/getgeometry?' in url:raise OSError('private timeout detail')
   if 'gdacsFL' in url:return point
   if 'gdacsTC' in url:return gdacs()
   if 'gsfc.nasa' in url:return {'events':[]}
   if 'gdacsWF' in url:return {'type':'FeatureCollection','features':[]}
   return vic()
  with patch.object(hi,'read_json',side_effect=failed_geometry):failed=hi.fetch_hazards()
  failure=next(s for s in failed['sources'] if s['id']=='gdacs-fl')
  self.assertEqual(failure['status'],'error');self.assertTrue(failure['geometry_acquisition_failed']);self.assertEqual(failure['features'],[])
  c.fetch_fn=lambda:failed;c.refresh();self.wait(c);after=c.status()
  source=next(s for s in after['sources'] if s['id']=='gdacs-fl');self.assertEqual(source['status'],'stale');self.assertTrue(source['geometry_acquisition_failed'])
  old_feature=before['features'][0];retained=next(f for f in after['features'] if f['properties']['source_id']=='gdacs-fl')
  self.assertEqual(retained['geometry'],old_feature['geometry']);self.assertEqual(retained['properties']['retrieved_at'],old_feature['properties']['retrieved_at']);self.assertEqual(retained['properties']['status'],'stale')
  self.assertNotIn('private timeout',json.dumps(after))
  # Initial acquisition failure has visible error, never fabricated geometry.
  fresh=hi.HazardIntelligence(Path(self.tmp.name)/'initial-failure.json',fetch_fn=lambda:{'sources':[failure]},clock=lambda:self.now);self.caches.append(fresh)
  fresh.refresh();self.wait(fresh);self.assertEqual(fresh.status()['status'],'error');self.assertEqual(fresh.status()['features'],[])
  # An authoritative successful EMPTY geometry collection is a replacement.
  def successful_empty(url):
   if '/polygons/getgeometry?' in url:return {'type':'FeatureCollection','features':[]}
   return failed_geometry(url)
  with patch.object(hi,'read_json',side_effect=successful_empty):empty=hi.fetch_hazards()
  source=next(s for s in empty['sources'] if s['id']=='gdacs-fl');self.assertEqual(source['status'],'ok');self.assertFalse(source.get('geometry_acquisition_failed',False))
  c.fetch_fn=lambda:empty;c.refresh();self.wait(c)
  self.assertFalse(any(f['properties']['source_id']=='gdacs-fl' for f in c.status()['features']))
 def test_empty_layer_reports_degraded_relevant_sources(self):
  failed={'id':'gdacs-fl','status':'error','features':[],'error':'Geometry acquisition failed','gaps':['No current flood geometry established.']}
  healthy=hi.parse_feed({'type':'FeatureCollection','features':[]},'vic',self.now)
  c=self.cache(lambda:{'sources':[failed,healthy]});c.refresh();self.wait(c)
  flood=next(l for l in c.status()['layers'] if l['id']=='floods')
  self.assertEqual(flood['count'],0);self.assertEqual(flood['status'],'partial');self.assertIn('No current flood geometry established.',flood['gaps'])
  c.fetch_fn=lambda:{'sources':[failed]};c.refresh();self.wait(c)
  flood=next(l for l in c.status()['layers'] if l['id']=='floods');self.assertEqual(flood['status'],'error')
  empty=hi.parse_feed({'type':'FeatureCollection','features':[]},'gdacs-fl',self.now)
  c.fetch_fn=lambda:{'sources':[empty,healthy]};c.refresh();self.wait(c)
  flood=next(l for l in c.status()['layers'] if l['id']=='floods');self.assertEqual(flood['status'],'empty')
