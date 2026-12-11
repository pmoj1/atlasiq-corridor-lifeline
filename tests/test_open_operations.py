"""Offline provider fixtures and real cache/thread/quota behavior."""
import copy
import gzip
from datetime import datetime, timezone, timedelta
from email.message import Message
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from corridor_lifeline.open_operations import (OpenOperations, parse_roads, parse_aircraft, read_json,
    AllowedRedirect, AIRCRAFT_URL, AIRCRAFT_BUDGET)

FIXTURES=Path(__file__).resolve().parents[1]/'artifacts/hazards/review'
NOW=datetime(2026,12,10,6,12,10,tzinfo=timezone.utc)
ROAD={'type':'FeatureCollection','features':[{'type':'Feature','geometry':{'type':'LineString','coordinates':[[115,-32],[116,-32]]},'properties':{'Id':1,'Location':'Provider fixture','ClosureTyp':'Road open with caution','UpdateDate':'10/12/2026 13:56:07'}}]}
AIR={'now':NOW.timestamp()*1000,'msg':'No error','ac':[{'hex':'abc123','lat':-31.95,'lon':115.86,'seen_pos':10,'flight':'TEST   ','type':'adsb_icao'}]}

class OpenOperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'operations.json';self.now=NOW
    def service(self,**kw):
        s=OpenOperations(self.path,fetch_roads_fn=lambda:copy.deepcopy(ROAD),fetch_aircraft_fn=kw.pop('fetch_aircraft_fn',lambda:copy.deepcopy(AIR)),clock=lambda:self.now,**kw);self.addCleanup(s.close);return s
    def refresh(self,s):
        s.refresh()
        with s.condition:self.assertTrue(s.condition.wait_for(lambda:not s.checking,timeout=3))
        return s.status()
    def test_actual_saved_payloads_parse_without_live_requests(self):
        if not (FIXTURES/'roads-actual.json').exists():self.skipTest('Captured external audit fixtures absent in this checkout')
        roads=parse_roads(json.loads((FIXTURES/'roads-actual.json').read_text()),NOW)
        aircraft=parse_aircraft(json.loads((FIXTURES/'aircraft-actual.json').read_text()),NOW)
        self.assertEqual(len(roads['features']),1);self.assertEqual(len(aircraft['features']),86)
        self.assertEqual(roads['features'][0]['properties']['closure_type'],'Road open with caution')
    def test_road_notice_is_not_promoted_to_closure_or_observation(self):
        p=parse_roads(ROAD,NOW)['features'][0]['properties'];self.assertEqual(p['closure_type'],'Road open with caution');self.assertIsNone(p['observed_at']);self.assertEqual(p['provider_updated_raw'],'10/12/2026 13:56:07')
    def test_aircraft_position_time_and_position_are_not_interpolated(self):
        f=parse_aircraft(AIR,NOW)['features'][0];self.assertEqual(f['geometry']['coordinates'],[115.86,-31.95]);self.assertEqual(f['properties']['observed_at'],(NOW-timedelta(seconds=10)).isoformat());self.assertEqual(f['properties']['name'],'TEST')
    def test_invalid_coordinates_and_missing_position_time_remain_gaps(self):
        payload=copy.deepcopy(AIR);payload['ac'].append({'hex':'bad','lat':99,'lon':1});payload['ac'][0].pop('seen_pos');r=parse_aircraft(payload,NOW);self.assertEqual(r['invalid_features'],1);self.assertEqual(r['status'],'partial');self.assertEqual(r['features'][0]['properties']['status'],'stale')
    def test_aircraft_stales_after_120_seconds_without_new_fetch(self):
        s=self.service();self.refresh(s);original=copy.deepcopy(s.state);self.now+=timedelta(seconds=121);result=s.status();f=next(f for f in result['features'] if f['properties']['layer']=='aircraft');self.assertEqual(f['properties']['status'],'stale');self.assertEqual(s.state,original)
    def test_restart_restores_geometry_and_durable_attempt_count(self):
        s=self.service();self.refresh(s);s.close();other=self.service();r=other.status();self.assertEqual(len(r['features']),2);self.assertEqual(r['aircraft_quota']['attempts_last_24h'],1);self.assertFalse(r['enabled'])
    def test_single_flight_and_minimum_attempt_interval(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def aircraft():calls.append(1);entered.set();release.wait(2);return AIR
        s=self.service(fetch_aircraft_fn=aircraft);s.refresh();self.assertTrue(entered.wait(2));s.refresh();release.set()
        with s.condition:s.condition.wait_for(lambda:not s.checking,3)
        self.refresh(s);self.assertEqual(len(calls),1);self.assertEqual(s.status()['aircraft_quota']['attempts_last_24h'],1)
        self.now+=timedelta(seconds=61);self.refresh(s);self.assertEqual(len(calls),2)
    def test_failed_attempt_counts_and_429_retry_after_survives_restart(self):
        calls=[];headers=Message();headers['Retry-After']='300'
        def fail():calls.append(1);raise HTTPError(AIRCRAFT_URL,429,'Rate limited',headers,None)
        s=self.service(fetch_aircraft_fn=fail);self.refresh(s);self.assertEqual(s.status()['aircraft_quota']['attempts_last_24h'],1);self.now+=timedelta(seconds=61);self.refresh(s);self.assertEqual(len(calls),1);s.close();s=self.service(fetch_aircraft_fn=fail);self.refresh(s);self.assertEqual(len(calls),1)
    def test_rolling_400_budget_blocks_outbound(self):
        calls=[];s=self.service(fetch_aircraft_fn=lambda:calls.append(1));s.state['aircraft_attempts']=[(NOW-timedelta(seconds=100+i)).isoformat() for i in range(AIRCRAFT_BUDGET)];s._persist();self.refresh(s);self.assertEqual(calls,[]);self.assertEqual(s.status()['aircraft_quota']['attempts_last_24h'],400)
    def test_failed_refresh_retains_original_source_time_and_geometry(self):
        s=self.service();self.refresh(s);prior=next(x for x in s.state['sources'] if x['id']=='roads');s.fetchers['roads']=lambda:(_ for _ in ()).throw(OSError('private detail'));self.now+=timedelta(seconds=61);r=self.refresh(s);retained=next(x for x in r['sources'] if x['id']=='roads');self.assertEqual(retained['retrieved_at'],prior['retrieved_at']);self.assertNotIn('private detail',json.dumps(r));self.assertEqual(retained['status'],'stale')
    def test_storage_failure_prevents_aircraft_outbound(self):
        calls=[];s=self.service(fetch_aircraft_fn=lambda:calls.append(1))
        with patch.object(s,'_persist',side_effect=OSError('disk unavailable')):r=self.refresh(s)
        self.assertEqual(calls,[]);self.assertIsNotNone(r['error'])
    def test_fixed_urls_redirect_host_and_response_size_are_bounded(self):
        with self.assertRaises(ValueError):read_json('https://example.com/private')
        from urllib.request import Request
        with self.assertRaises(ValueError):AllowedRedirect().redirect_request(Request(AIRCRAFT_URL),None,302,'',{},'http://127.0.0.1/private')
    def test_compressed_and_decoded_byte_limits(self):
        class Response:
            def __init__(self,raw):self.raw=raw
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,count):return self.raw[:count]
        class Opener:
            def __init__(self,raw):self.raw=raw
            def open(self,*args,**kwargs):return Response(self.raw)
        for raw in (b'x'*101,gzip.compress(b'x'*1000)):
            with self.subTest(compressed=raw[:2]==b'\x1f\x8b'), patch('corridor_lifeline.open_operations.MAX_BYTES',100),patch('corridor_lifeline.open_operations.build_opener',return_value=Opener(raw)):
                with self.assertRaises(ValueError):read_json(AIRCRAFT_URL)
    def test_malformed_cache_remains_visible(self):
        self.path.write_text('{"version":1,"sources":[],"aircraft_attempts":["invalid"]}');s=self.service();self.assertIsNotNone(s.status()['error'])
    def test_scheduler_runs_without_browser_and_close_stops(self):
        s=self.service();s.start(900)
        with s.condition:self.assertTrue(s.condition.wait_for(lambda:bool(s.state['sources']) and not s.checking,3))
        self.assertTrue(s.status()['scheduler_alive']);s.close();self.assertFalse(s.status()['scheduler_alive']);self.assertFalse(s.status()['enabled'])
    def test_blocked_manual_refresh_is_not_a_provider_failure(self):
        s=self.service();self.refresh(s);r=self.refresh(s);source=next(x for x in r['sources'] if x['id']=='aircraft');self.assertIsNone(source['error']);self.assertIn('no request sent',source['quota_notice']);self.assertEqual(source['status'],'ok')
    def test_invalid_source_cache_does_not_crash_constructor(self):
        self.path.write_text('{"version":1,"sources":["invalid"]}');s=self.service();self.assertIsNotNone(s.status()['error'])
    def test_corrupt_existing_quota_fails_closed_through_refresh_and_restart(self):
        self.path.write_text('{corrupt quota cache');calls=[];s=self.service(fetch_aircraft_fn=lambda:calls.append(1));r=self.refresh(s)
        self.assertEqual(calls,[]);self.assertTrue(r['aircraft_quota']['recovery_required']);self.assertIsNone(r['aircraft_quota']['attempts_last_24h']);self.assertIsNotNone(r['error']);self.assertTrue(any(f['properties']['layer']=='roads' for f in r['features']))
        receipt=next(x for x in r['sources'] if x['id']=='aircraft');self.assertIn('operator recovery',receipt['quota_notice']);s.close();other=self.service(fetch_aircraft_fn=lambda:calls.append(1));r=self.refresh(other);self.assertTrue(r['aircraft_quota']['recovery_required']);self.assertEqual(calls,[]);self.assertIsNotNone(r['error'])
    def test_existing_cache_without_quota_ledger_cannot_reset_budget(self):
        self.path.write_text('{"version":1,"sources":[]}');calls=[];s=self.service(fetch_aircraft_fn=lambda:calls.append(1));self.refresh(s);self.assertEqual(calls,[]);self.assertTrue(s.status()['aircraft_quota']['recovery_required'])
    def test_unreadable_existing_cache_fails_closed_but_missing_first_run_does_not(self):
        self.path.mkdir();calls=[];s=self.service(fetch_aircraft_fn=lambda:calls.append(1));self.refresh(s);self.assertEqual(calls,[]);self.assertTrue(s.status()['aircraft_quota']['recovery_required'])
    def test_interval_validation(self):
        s=self.service()
        for value in (True,0,59,float('nan'),86401):
            with self.assertRaises(ValueError):s.start(value)

if __name__=='__main__':unittest.main()
