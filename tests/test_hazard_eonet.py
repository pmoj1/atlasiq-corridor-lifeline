import copy
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch,Mock
import io
from corridor_lifeline import hazard_intelligence as hi

def event(key='EONET_1',category='wildfires',title='Prescribed Fire - example'):
 return {'id':key,'title':title,'closed':None,'link':'https://eonet.gsfc.nasa.gov/api/v3/events/'+key,
  'categories':[{'id':category,'title':category}],
  'sources':[{'id':'original','url':'https://agency.example.test/event/1'}],
  'geometry':[{'date':'2026-12-10T00:00:00Z','type':'Point','coordinates':[130,-20]},
              {'date':'2026-12-09T00:00:00Z','type':'Point','coordinates':[131,-21]}]}

class EonetTests(unittest.TestCase):
 def setUp(self):self.now=datetime(2026,12,11,tzinfo=timezone.utc)
 def test_latest_geometry_prescribed_title_no_active_observation_claim(self):
  result=hi.parse_eonet({'events':[event()]},self.now);self.assertEqual(result['count'],1)
  f=result['features'][0];p=f['properties'];self.assertEqual(f['geometry'],{'type':'Point','coordinates':[130,-20]})
  self.assertEqual(p['name'],'Prescribed Fire - example');self.assertEqual(p['categories'][0]['id'],'wildfires')
  self.assertEqual(p['geometry_role'],'curated_event_location');self.assertEqual(p['temporal_state'],'curated_open_unconfirmed_active')
  self.assertIsNone(p['observed_at']);self.assertIsNone(p['closed']);self.assertEqual(p['geometry_date'],'2026-12-10T00:00:00Z');self.assertIn('prescribed fires',p['notice'])
 def test_polygon_preserved_and_non_eonet_points_rejected(self):
  row=event();ring=[[179,0],[-179,0],[-179,1],[179,0]]
  row['geometry'][0].update(type='Polygon',coordinates=[ring]);parsed=hi.parse_eonet({'events':[row]},self.now)
  self.assertEqual(parsed['features'][0]['geometry']['coordinates'],[ring]);self.assertEqual(parsed['features'][0]['properties']['geometry_role'],'curated_event_area')
  with tempfile.TemporaryDirectory() as tmp:
   cache=hi.HazardIntelligence(Path(tmp)/'hazards.json');point=hi.parse_eonet({'events':[event()]},self.now)
   cache._validate({'sources':[point]});wrong=copy.deepcopy(point);wrong['id']='gdacs-fl'
   with self.assertRaises(ValueError):cache._validate({'sources':[wrong]})
   cache.close()
 def test_storm_classification_and_unsupported_categories_omitted(self):
  rows=[event('EONET_A','severeStorms','Severe thunderstorms'),event('EONET_B','severeStorms','Tropical Cyclone Example'),event('EONET_C','severeStorms','Hurricane Example'),event('EONET_D','volcanoes','Volcano')]
  parsed=hi.parse_eonet({'events':rows},self.now);self.assertEqual(parsed['count'],2)
  self.assertTrue(all(f['properties']['layer']=='cyclones' for f in parsed['features']));self.assertTrue(any('no explicit cyclone' in gap for gap in parsed['gaps']))
 def test_bad_geometry_timestamps_and_unsafe_references(self):
  rows=[]
  for key,change in [('EONET_N',{'coordinates':[float('nan'),0]}),('EONET_F',{'date':'2030-01-01T00:00:00Z'}),('EONET_B',{'coordinates':[True,0]}),('EONET_O',{'coordinates':[200,0]})]:
   row=event(key);row['geometry'][0].update(change);rows.append(row)
  parsed=hi.parse_eonet({'events':rows},self.now);self.assertEqual(parsed['count'],0);self.assertEqual(parsed['invalid_count'],4)
  row=event();row['sources']=[{'id':'bad','url':'javascript:alert(1)'},{'id':'bad2','url':'https://user:secret@example.test/x'},{'id':'good','url':'https://agency.example.test/original'}]
  row['closed']='2026-12-10T02:00:00Z';parsed=hi.parse_eonet({'events':[row]},self.now);p=parsed['features'][0]['properties']
  self.assertEqual(len(p['references']),1);self.assertNotIn('secret',json.dumps(parsed));self.assertEqual(p['event_url'],'https://agency.example.test/original');self.assertEqual(p['temporal_state'],'curated_closed')
 def test_persistence_read_only_counts_and_failure_retention(self):
  with tempfile.TemporaryDirectory() as tmp,patch.object(socket.socket,'connect',side_effect=AssertionError('Offline test')):
   calls=[];path=Path(tmp)/'hazards.json'
   def fetch():calls.append(1);return {'sources':[hi.parse_eonet({'events':[event()]},self.now)]}
   cache=hi.HazardIntelligence(path,fetch_fn=fetch,clock=lambda:self.now)
   self.assertEqual(cache.status()['status'],'not_checked');self.assertEqual(calls,[]);cache.refresh()
   with cache.condition:self.assertTrue(cache.condition.wait_for(lambda:not cache.checking,timeout=2))
   before=cache.status();fires=next(l for l in before['layers'] if l['id']=='fires');self.assertEqual(fires['geometry_counts']['Point'],1);self.assertEqual(fires['geometry_role_counts'],{'curated_event_location':1})
   cache.close();restored=hi.HazardIntelligence(path,fetch_fn=lambda:(_ for _ in ()).throw(OSError('secret')),clock=lambda:self.now)
   self.assertFalse(restored.status()['enabled']);self.assertEqual(restored.status()['features'],before['features']);restored.refresh()
   with restored.condition:self.assertTrue(restored.condition.wait_for(lambda:not restored.checking,timeout=2))
   after=restored.status();self.assertEqual(after['features'][0]['properties']['status'],'stale');self.assertEqual(after['features'][0]['properties']['retrieved_at'],before['features'][0]['properties']['retrieved_at']);self.assertNotIn('secret',json.dumps(after));restored.close()
 def test_fixed_url_transport_and_event_limit(self):
  opener=Mock();opener.open.return_value=io.BytesIO(json.dumps({'events':[event()]}).encode())
  with patch.object(hi,'build_opener',return_value=opener):self.assertEqual(hi.read_json(hi.EONET_URL)['events'][0]['id'],'EONET_1')
  self.assertEqual(opener.open.call_args.args[0].full_url,hi.EONET_URL)
  with self.assertRaises(ValueError):hi.read_json(hi.EONET_URL+'&url=https://evil.test')
  rows=[event('EONET_'+str(i)) for i in range(101)];result=hi.parse_eonet({'events':rows},self.now)
  self.assertEqual(result['count'],100);self.assertTrue(any('request cap' in gap for gap in result['gaps']))
