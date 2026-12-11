import copy
from datetime import datetime,timezone,timedelta
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
from corridor_lifeline import global_intelligence as gi
from corridor_lifeline import mining_monitor as mm

class GlobalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.now=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0)
        self.services=[];self.network=patch.object(socket.socket,'connect',side_effect=AssertionError('Offline test'));self.network.start()
    def tearDown(self):
        for service in self.services:service.close()
        self.network.stop();self.tmp.cleanup()
    def payload(self,count=1):
        timestamp=int(self.now.timestamp()*1000)
        return {'type':'FeatureCollection','metadata':{'generated':timestamp},'features':[{'type':'Feature','id':'quake'+str(i),
            'geometry':{'type':'Point','coordinates':[130,-20,10]},'properties':{'time':timestamp-1000,'updated':timestamp,'mag':3.4,'place':'Actual provider fixture','url':'https://earthquake.usgs.gov/earthquakes/eventpage/id'}} for i in range(count)]}
    def weather(self):
        return {'status':'ok','fetched_at':self.now.isoformat(),'model_run_at':None,'source_url':mm.SOURCE,'model':mm.MODEL,
                'sites':[dict(site,hours=[{'time':(self.now+timedelta(hours=i)).isoformat(),'rain_mm':0,'wind_kmh':10,'temp_c':20} for i in range(48)]) for site in mm.AUSTRALIA_SITES]}
    def service(self,events=None,weather=None):
        service=gi.GlobalIntelligence(Path(self.tmp.name)/'global.json',fetch_events_fn=events or (lambda:gi.parse_events(self.payload(),self.now)),fetch_australia_fn=weather or self.weather,clock=lambda:self.now)
        self.services.append(service);return service
    def wait(self,service):
        with service.condition:self.assertTrue(service.condition.wait_for(lambda:not service.checking,timeout=3))
    def test_read_only_start_and_restart_provenance(self):
        calls=[];service=self.service(events=lambda:(calls.append(1) or gi.parse_events(self.payload(),self.now)))
        for _ in range(3):self.assertEqual(service.status()['status'],'not_checked')
        self.assertEqual(calls,[]);service.refresh();self.wait(service);snapshot=service.status()
        self.assertEqual(len(calls),1);self.assertEqual(snapshot['events']['count'],1);self.assertEqual(len(snapshot['australia']['sites']),17)
        props=snapshot['events']['features'][0]['properties'];self.assertNotEqual(props['observed_at'],props['retrieved_at']);self.assertFalse(props['simulated'])
        self.assertIsNone(snapshot['australia']['model_run_at']);self.assertTrue(any('Model initialization' in g for g in snapshot['australia']['gaps']))
        service.close();restored=self.service();self.assertEqual(restored.status()['events'],snapshot['events']);self.assertFalse(restored.status()['enabled'])
        self.assertEqual(calls,[1]);json.dumps(restored.status(),allow_nan=False)
    def test_failed_refresh_retains_cache_and_read_time_stale(self):
        service=self.service();service.refresh();self.wait(service);before=service.status()
        def failed():raise OSError('private transport secret')
        service.fetch_events_fn=failed;service.fetch_australia_fn=failed;service.refresh();self.wait(service)
        after=service.status();self.assertEqual(after['events']['status'],'stale');self.assertEqual(after['australia']['status'],'stale')
        self.assertEqual(after['events']['fetched_at'],before['events']['fetched_at']);self.assertEqual(after['australia']['sites'],before['australia']['sites'])
        self.assertNotIn('private transport',json.dumps(after));self.now+=timedelta(hours=2)
        aged=service.status();self.assertEqual(aged['events']['features'][0]['properties']['status'],'stale');self.assertEqual(aged['events']['generated_at'],before['events']['generated_at'])
    def test_first_failure_empty_success_and_singleflight(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def blocking():entered.set();release.wait(2);calls.append(1);return gi.parse_events(self.payload(0),self.now)
        service=self.service(events=blocking);service.refresh(australia=False);self.assertTrue(entered.wait(1))
        for _ in range(5):service.refresh(australia=False)
        release.set();self.wait(service);status=service.status();self.assertEqual(calls,[1]);self.assertTrue(status['events']['available']);self.assertTrue(status['events']['configured']);self.assertEqual(status['events']['count'],0)
        self.assertIn('not an operational all-clear',status['events']['notice'])
        service2=gi.GlobalIntelligence(Path(self.tmp.name)/'failed.json',fetch_events_fn=lambda:(_ for _ in ()).throw(ValueError('secret')),clock=lambda:self.now);self.services.append(service2)
        service2.refresh(australia=False);self.wait(service2);self.assertEqual(service2.status()['events']['status'],'error');self.assertFalse(service2.status()['events']['available'])
    def test_parser_rejects_bad_records_limits_and_preserves_observation(self):
        data=self.payload(2);data['features'][1]['geometry']['coordinates']=[float('nan'),0];result=gi.parse_events(data,self.now)
        self.assertEqual(result['rejected_count'],1);self.assertEqual(result['status'],'partial')
        self.assertEqual(result['features'][0]['properties']['source_url'],data['features'][0]['properties']['url'])
        for mutation in (lambda d:d['metadata'].update(generated=True),lambda d:d['metadata'].update(generated=(self.now+timedelta(days=1)).timestamp()*1000)):
            data=self.payload();mutation(data)
            with self.assertRaises(ValueError):gi.parse_events(data,self.now)
        result=gi.parse_events(self.payload(gi.MAX_FEATURES+1),self.now);self.assertEqual(result['count'],gi.MAX_FEATURES);self.assertEqual(result['truncated_count'],1)
        data=self.payload();data['features'][0]['properties']['url']='https://evil.test/path';self.assertEqual(gi.parse_events(data,self.now)['features'][0]['properties']['source_url'],'https://earthquake.usgs.gov/earthquakes/map/')
    def test_transport_size_timeout_and_allowlist(self):
        opener=unittest.mock.Mock();opener.open.return_value=io.BytesIO(json.dumps(self.payload()).encode())
        with patch.object(gi,'build_opener',return_value=opener),patch.object(gi,'utcnow',return_value=self.now):result=gi.fetch_events()
        request=opener.open.call_args.args[0];self.assertEqual(request.full_url,gi.USGS_URL);self.assertEqual(opener.open.call_args.kwargs['timeout'],10);self.assertEqual(result['count'],1)
        opener.open.return_value=io.BytesIO(b'x'*(gi.MAX_BYTES+1))
        with patch.object(gi,'build_opener',return_value=opener),self.assertRaises(ValueError):gi.fetch_events()
        handler=gi._USGSRedirect()
        for url in ('http://earthquake.usgs.gov/x','https://localhost/x','https://earthquake.usgs.gov.evil.test/x','https://u:p@earthquake.usgs.gov/x'):
            with self.assertRaises(ValueError):handler.redirect_request(None,None,302,'',{},url)
    def test_persistence_failure_and_corrupt_cache_explicit(self):
        service=self.service()
        with patch.object(service,'_persist',side_effect=OSError('disk detail')):service.refresh();self.wait(service)
        self.assertEqual(service.status()['status'],'storage_error');self.assertNotIn('disk detail',json.dumps(service.status()))
        Path(self.tmp.name,'global.json').write_text('{invalid')
        restored=self.service();self.assertEqual(restored.status()['status'],'storage_error');self.assertFalse(restored.status()['events']['available'])
    def test_scheduler_explicit_no_constructor_network_and_stop(self):
        calls=[];service=self.service(events=lambda:(calls.append(1) or gi.parse_events(self.payload(),self.now)))
        service.start(60)
        with service.condition:self.assertTrue(service.condition.wait_for(lambda:bool(calls) and not service.checking,timeout=3))
        self.assertTrue(service.status()['enabled']);service.close();self.assertFalse(service.status()['enabled'])
        self.assertFalse(service.scheduler.is_alive());self.assertEqual(calls,[1])
        for interval in (True,0,float('inf'),59):
            with self.assertRaises(ValueError):self.service().start(interval)
        for flags in ({'events':False,'australia':False},{'events':'yes'}):
            with self.assertRaises(ValueError):self.service().refresh(**flags)
    def test_selective_busy_refresh_not_silently_dropped(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def blocking():entered.set();release.wait(2);return gi.parse_events(self.payload(),self.now)
        service=self.service(events=blocking,weather=lambda:(calls.append('weather') or self.weather()))
        service.refresh(australia=False);self.assertTrue(entered.wait(1))
        self.assertEqual(service.status()['refresh_sources'],{'events':True,'australia':False})
        with self.assertRaises(ValueError):service.refresh(events=False,australia=True)
        self.assertEqual(calls,[]);release.set();self.wait(service)
        service.refresh(events=False,australia=True);self.wait(service);self.assertEqual(calls,['weather'])
        self.assertIsNone(service.status()['refresh_sources'])
    def test_scheduler_busy_different_selection_remains_alive(self):
        entered=threading.Event();release=threading.Event();scheduled=threading.Event();calls=[]
        def events():
            entered.set();release.wait(2);calls.append('events')
            return gi.parse_events(self.payload(),self.now)
        service=self.service(events=events)
        service.refresh(australia=False);self.assertTrue(entered.wait(1))
        original_wait=service.condition.wait_for
        def observed_wait(predicate,timeout=None):
            if threading.current_thread().name=='AtlasIQ-global-scheduler':scheduled.set()
            return original_wait(predicate,timeout)
        with patch.object(service.condition,'wait_for',side_effect=observed_wait):
            service.start(60)
            self.assertTrue(scheduled.wait(1),'Busy scheduler must enter its next-cycle wait')
            status=service.status()
            self.assertTrue(status['scheduler_alive']);self.assertTrue(status['enabled']);self.assertIsNotNone(status['next_check_at'])
            self.assertEqual(status['refresh_sources'],{'events':True,'australia':False})
            release.set();self.wait(service)
            self.assertTrue(service.status()['scheduler_alive']);self.assertEqual(calls,['events'])
            service.close();self.assertFalse(service.status()['scheduler_alive'])
