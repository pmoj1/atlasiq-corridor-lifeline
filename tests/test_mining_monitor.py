import copy
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from corridor_lifeline import mining_monitor as mm


class MiningMonitorTests(unittest.TestCase):
    def row(self, site, now):
        units = dict(mm.UNITS)
        values = {'temperature_2m': 24, 'wind_speed_10m': 10, 'precipitation': 0}
        for key, (_, unit, _, _) in mm.ANALYST_FIELDS.items():
            units[key] = unit
            values[key] = 50 if key != 'pressure_msl' else 1000
        start = now.replace(minute=0, second=0, microsecond=0)
        return {'latitude':site['lat'], 'longitude':site['lon'], 'utc_offset_seconds':0,
                'hourly_units':units, 'hourly':dict(time=[(start+timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M') for i in range(48)],
                                                 **{k:[v]*48 for k,v in values.items()})}

    def weather(self, now=None):
        now = now or datetime.now(timezone.utc)
        return {'status':'ok', 'fetched_at':now.isoformat(), 'model_run_at':None,
                'sites':[{'name':'Demo mine', 'hours':[{'time':now.isoformat(), 'rain_mm':0}]}]}

    def wait_checks(self, monitor, count):
        deadline = time.monotonic()+3
        with monitor.condition:
            while len(monitor.history)<count and time.monotonic()<deadline:
                monitor.condition.wait(.05)
        self.assertGreaterEqual(len(monitor.history), count)

    def disable_and_settle(self, monitor):
        # Disabling does not cancel a check already in flight; wait for that
        # worker cycle to finish before asserting on derived status/history.
        monitor.configure(False)
        deadline = time.monotonic()+15
        with monitor.condition:
            while monitor.checking and time.monotonic()<deadline:
                monitor.condition.wait(.05)
            self.assertFalse(monitor.checking, 'Monitor check did not settle after disabling')

    def test_real_source_units_and_partial_fields(self):
        now = datetime.now(timezone.utc)
        rows = [self.row(s, now) for s in mm.SITES]
        def fetch(rows):
            with patch.object(mm, 'urlopen', return_value=io.BytesIO(json.dumps(rows).encode())) as call:
                result = mm.fetch_weather()
                self.assertEqual(call.call_args.kwargs['timeout'],10)
                self.assertIn('latitude=7.2%2C6.1%2C5.3%2C6.0',call.call_args.args[0])
                self.assertEqual(result['request_url'],call.call_args.args[0])
                return result
        result=fetch(rows)
        self.assertEqual(result['status'],'ok')
        self.assertIsNone(result['model_run_at'])
        self.assertEqual(len(result['sites']),4)
        rows[0]['hourly']['precipitation'][0]=None
        self.assertEqual(fetch(rows)['status'],'partial')
        rows[0]['hourly_units']['temperature_2m']='F'
        self.assertEqual(fetch(rows)['status'],'unavailable')

    def test_stale_source_and_sanitized_network_failure(self):
        old=datetime.now(timezone.utc)-timedelta(days=1)
        rows=[self.row(s,old) for s in mm.SITES]
        with patch.object(mm,'urlopen',return_value=io.BytesIO(json.dumps(rows).encode())):
            self.assertEqual(mm.fetch_weather()['status'],'unavailable')
        with patch.object(mm,'urlopen',side_effect=OSError('secret-api-token')):
            result=mm.fetch_weather()
        self.assertNotIn('secret-api-token',json.dumps(result))
        self.assertEqual(result['status'],'unavailable')

    def test_background_checks_no_read_fetch_and_restart_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'monitor.json'
            calls=[]
            def fetch():
                calls.append(1)
                return self.weather()
            monitor=mm.Monitor(path,fetch,interval_seconds=.03)
            monitor.start()
            for _ in range(3): monitor.status()
            self.assertEqual(calls,[])
            monitor.configure(True)
            self.wait_checks(monitor,2)
            self.disable_and_settle(monitor)
            count=len(calls)
            time.sleep(.08)
            self.assertEqual(len(calls),count)
            monitor.stop()
            restored=mm.Monitor(path,fetch)
            self.assertFalse(restored.status()['enabled'])
            self.assertEqual(restored.status()['history'],monitor.status()['history'])
            restored.stop()

    def test_failed_check_retains_original_snapshot_and_read_time_aging(self):
        with tempfile.TemporaryDirectory() as tmp:
            original=self.weather()
            responses=iter([original, OSError('secret')])
            def fetch():
                result=next(responses)
                if isinstance(result,Exception): raise result
                return result
            monitor=mm.Monitor(Path(tmp)/'monitor.json',fetch,.03)
            monitor.configure(True)
            self.wait_checks(monitor,2)
            self.disable_and_settle(monitor)
            result=monitor.status()
            self.assertEqual(result['status'],'stale')
            self.assertEqual(result['weather']['fetched_at'],original['fetched_at'])
            self.assertEqual(result['history'][-1]['status'],'error')
            monitor.stop()
            with monitor.condition: monitor.error=None
            with patch.object(mm,'utcnow',return_value=datetime.now(timezone.utc)+timedelta(hours=2)):
                self.assertEqual(monitor.status()['weather']['status'],'stale')
            self.assertEqual(original['status'],'ok')

    def test_first_failure_is_error_not_unchecked(self):
        with tempfile.TemporaryDirectory() as tmp:
            def failed(): raise OSError('private transport detail')
            monitor=mm.Monitor(Path(tmp)/'monitor.json',failed,900)
            monitor.configure(True)
            self.wait_checks(monitor,1)
            self.disable_and_settle(monitor)
            self.assertEqual(monitor.status()['status'],'error')
            self.assertIsNone(monitor.status()['weather'])
            monitor.stop()

    def test_single_flight_and_bounded_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            active=0
            highest=0
            lock=threading.Lock()
            def fetch():
                nonlocal active,highest
                with lock:
                    active+=1
                    highest=max(highest,active)
                time.sleep(.002)
                with lock: active-=1
                return self.weather()
            monitor=mm.Monitor(Path(tmp)/'monitor.json',fetch,.001)
            monitor.configure(True)
            for _ in range(20): monitor.configure(True)
            deadline=time.monotonic()+3
            while len(monitor.history)<24 and time.monotonic()<deadline: time.sleep(.01)
            time.sleep(.02)
            monitor.stop()
            self.assertEqual(highest,1)
            self.assertEqual(len(monitor.status()['history']),24)

    def test_malformed_persisted_weather_is_explicit_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'monitor.json'
            for sites in ([1], [{'hours':[1]}], [{'hours':[]}], 'not-sites'):
                path.write_text(json.dumps({'weather':dict(self.weather(),sites=sites)}))
                monitor=mm.Monitor(path)
                status=monitor.status()
                self.assertEqual(status['status'],'error')
                self.assertIsNone(status['weather'])
                self.assertFalse(status['enabled'])
                monitor.stop()

    def test_interval_and_toggle_validation(self):
        for interval in (0,-1,float('inf'),True):
            with self.assertRaises(ValueError): mm.Monitor('unused',interval_seconds=interval)
        with tempfile.TemporaryDirectory() as tmp:
            monitor=mm.Monitor(Path(tmp)/'monitor.json')
            with self.assertRaises(ValueError): monitor.configure('true')
            monitor.stop()
