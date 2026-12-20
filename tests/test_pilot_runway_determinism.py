"""A121 focused proof: pilot runway/options determinism and idempotence.

Existing coverage already proves pure options repeat calls are byte-identical
and reading input unchanged (tests/test_pilot_options_invariants.py:245-281),
and a few spot re-reads compare HTTP payloads excluding as_of
(tests/test_pilot_delivery_runway.py:253-257; test_pilot_reserve_threshold.py:329-332;
test_pilot_runway_freshness.py:293-295). This file covers the remaining
unasserted invariants only:
- pure runway + options repeat calls identical across parameter/site edge cases
  with neither reading nor parameters/query dicts mutated and key order irrelevant;
- repeated option application does not drift or compound (top-up, delivery,
  burn reduction, combined values stay fixed across repeats);
- live HTTP repeated valid runway/options GET requests with bounded query
  parameters return identical runway/headline/options (excluding response
  as_of), set no cookie, and leave stored readings/audit/session state unchanged.

Synthetic temp SQLite/loopback and pure-function fixtures only; no real data,
secrets, deployment, provider calls or package installs.
"""
from datetime import datetime, timedelta, timezone
import copy
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion, pilot_options
from corridor_lifeline.mining_server import MiningService

TOKEN = 'd' * 32
PASSWORD = 'correct-horse-A1'
EMAIL = 'synthetic-a121@example.invalid'
MEASURED = '2026-12-20T06:00:00+08:00'
DELIVERY = '2026-12-20T16:00:00+08:00'


def synthetic_reading(**overrides):
    reading = {
        'site_id': 'synthetic-determinism-site',
        'measured_at': MEASURED,
        'tank_capacity_l': 500000.0,
        'fuel_level_l': 185000.0,
        'burn_lph': 4200.0,
        'reserve_l': 50000.0,
        'next_delivery_at': DELIVERY,
        'next_delivery_l': 120000.0,
        'delivery_confirmed': True,
    }
    reading.update(overrides)
    return reading


def option(result, option_id):
    for entry in result['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotRunwayDeterminismPureTests(unittest.TestCase):
    def test_same_inputs_twice_identical_and_no_input_or_params_mutation(self):
        cases = [
            (synthetic_reading(), None, False, False),
            (synthetic_reading(), {
                'delivery_advance_hours': 4.0, 'safety_buffer_hours': 8.0,
                'topup_litres': 50000.0, 'topup_litres_supplied': True,
                'target_runway_hours': 60.0, 'burn_reduction_pct': 25.0},
             False, False),
            (synthetic_reading(delivery_confirmed=False), None, True, False),
            (synthetic_reading(fuel_level_l=40000.0), None, False, True),
            (synthetic_reading(next_delivery_at=None, next_delivery_l=None,
                               delivery_confirmed=False), None, False, False),
            (synthetic_reading(burn_lph=0.0), None, False, False),
            (synthetic_reading(burn_lph=1.1e-303), {
                'burn_reduction_pct': 90.0, 'target_runway_hours': 8760.0,
                'topup_litres_supplied': False}, False, False),
            (synthetic_reading(burn_lph=1e308, tank_capacity_l=1.7976931348623157e308,
                               fuel_level_l=1.7976931348623157e308, reserve_l=0.0),
             {'topup_litres': 10000000.0, 'topup_litres_supplied': True,
              'burn_reduction_pct': 90.0, 'target_runway_hours': 8760.0},
             False, False),
        ]
        for index, (reading, parameters, stale, future) in enumerate(cases):
            with self.subTest(case=index):
                reading_snapshot = copy.deepcopy(reading)
                params_snapshot = copy.deepcopy(parameters)
                first = pilot_options.build_runway_options(
                    reading, stale=stale, future_clock_skew=future,
                    parameters=parameters)
                second = pilot_options.build_runway_options(
                    reading, stale=stale, future_clock_skew=future,
                    parameters=parameters)
                self.assertEqual(
                    json.dumps(first, sort_keys=True, allow_nan=False,
                               ensure_ascii=False),
                    json.dumps(second, sort_keys=True, allow_nan=False,
                               ensure_ascii=False))
                self.assertEqual(first, second)
                self.assertEqual(reading, reading_snapshot)
                self.assertEqual(parameters, params_snapshot)
                # Existing runway function is also pure and repeat-identical.
                runway_first = fuel_ingestion.runway(reading)
                runway_second = fuel_ingestion.runway(reading)
                self.assertEqual(runway_first, runway_second)
                self.assertEqual(reading, reading_snapshot)
                # Input dict key order must not change deterministic output.
                reversed_reading = {key: reading[key] for key in reversed(list(reading))}
                reversed_result = pilot_options.build_runway_options(
                    reversed_reading, stale=stale, future_clock_skew=future,
                    parameters=parameters)
                self.assertEqual(first, reversed_result)
                if isinstance(parameters, dict):
                    reversed_params = {key: parameters[key]
                                       for key in reversed(list(parameters))}
                    self.assertEqual(first, pilot_options.build_runway_options(
                        reading, stale=stale, future_clock_skew=future,
                        parameters=reversed_params))

    def test_repeated_option_application_does_not_drift_or_compound(self):
        reading = synthetic_reading()
        parameters = {
            'delivery_advance_hours': 0.0, 'safety_buffer_hours': 6.0,
            'topup_litres': 50000.0, 'topup_litres_supplied': True,
            'target_runway_hours': 48.0, 'burn_reduction_pct': 20.0,
        }
        reading_snapshot = copy.deepcopy(reading)
        params_snapshot = copy.deepcopy(parameters)
        outputs = []
        for iteration in range(5):
            result = pilot_options.build_runway_options(
                reading, parameters=parameters)
            outputs.append(json.dumps(result, sort_keys=True, allow_nan=False,
                                      ensure_ascii=False))
            self.assertEqual(len(result['options']['items']), 5)
            # Values are recalculated from the original reading each time, not
            # compounded across repeated calls.
            self.assertEqual(option(result, 'do_nothing')['hours_to_reserve'], 32.14)
            bring = option(result, 'bring_delivery_forward')
            self.assertEqual(bring['hours_to_reserve'], 60.71)
            self.assertEqual(bring['hours_gained'], 28.57)
            self.assertEqual(bring['modelled_arrival_hours'], 10.0)
            self.assertEqual(bring['delivery_litres'], 120000.0)
            topup = option(result, 'emergency_topup')
            self.assertEqual(topup['litres'], 50000.0)
            self.assertEqual(topup['hours_to_reserve'], 44.05)
            self.assertEqual(topup['hours_gained'], 11.9)
            burn = option(result, 'reduce_burn')
            self.assertEqual(burn['modelled_burn_lph'], 3360.0)
            self.assertEqual(burn['hours_to_reserve'], 40.18)
            self.assertEqual(burn['hours_gained'], 8.04)
            combined = option(result, 'combined_delivery_and_burn_reduction')
            self.assertEqual(combined['hours_to_reserve'], 75.89)
            self.assertEqual(combined['hours_gained'], 43.75)
        self.assertEqual(len(set(outputs)), 1)
        self.assertEqual(reading, reading_snapshot)
        self.assertEqual(parameters, params_snapshot)

    def test_optional_query_parse_is_deterministic_and_pure(self):
        query = {
            'delivery_advance_hours': ['4'],
            'safety_buffer_hours': ['8'],
            'topup_litres': ['50000'],
            'target_runway_hours': ['60'],
            'burn_reduction_pct': ['25'],
        }
        snapshot = copy.deepcopy(query)
        parsed = [pilot_options.parse_options_query(query) for _ in range(5)]
        self.assertEqual(len({json.dumps(item, sort_keys=True) for item in parsed}), 1)
        self.assertEqual(query, snapshot)
        reading = synthetic_reading()
        reading_snapshot = copy.deepcopy(reading)
        first = pilot_options.build_runway_options(reading, parameters=parsed[0])
        second = pilot_options.build_runway_options(reading, parameters=parsed[0])
        self.assertEqual(first, second)
        self.assertEqual(reading, reading_snapshot)
        self.assertEqual(query, snapshot)


class PilotRunwayDeterminismHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie = ''
        tenant = self.service.auth.create_tenant('Synthetic A121 Operator')
        self.service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': EMAIL, 'password': PASSWORD})
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';', 1)[0]
        measured = (
            datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        delivery = (
            datetime.now(timezone.utc) + timedelta(hours=9)).isoformat()
        self.reading_body = {
            'site_id': 'site-a121',
            'measured_at': measured,
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
            'next_delivery_at': delivery,
            'next_delivery_l': 120000,
            'delivery_confirmed': True,
        }
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings', body=self.reading_body)
        self.assertEqual(status, 201, payload)
        self.reading_id = payload['reading']['id']

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if self.cookie:
            headers['Cookie'] = self.cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw), resp.headers, raw
        return resp.status, raw, resp.headers, raw

    def snapshot_state(self):
        status, readings, _h, _r = self.request('/api/pilot/readings')
        self.assertEqual(status, 200)
        status, audit, _h, _r = self.request('/api/pilot/audit')
        self.assertEqual(status, 200)
        pilot_db = self.service.pilot_store._db
        auth_db = self.service.auth._db
        return {
            'readings_http': readings,
            'audit_http': audit,
            'pilot_readings_rows': pilot_db.execute(
                'SELECT COUNT(*) FROM pilot_readings').fetchone()[0],
            'pilot_audit_rows': pilot_db.execute(
                'SELECT COUNT(*) FROM pilot_audit').fetchone()[0],
            'sessions': auth_db.execute(
                'SELECT COUNT(*) FROM sessions').fetchone()[0],
            'active_sessions': auth_db.execute(
                'SELECT COUNT(*) FROM sessions WHERE revoked=0').fetchone()[0],
            'stored_payload': pilot_db.execute(
                'SELECT payload FROM pilot_readings WHERE id=?',
                (self.reading_id,)).fetchone()[0],
        }

    def test_http_repeated_runway_options_requests_identical_and_read_only(self):
        before = self.snapshot_state()
        query = ('?delivery_advance_hours=4&safety_buffer_hours=8'
                 '&topup_litres=50000&target_runway_hours=60'
                 '&burn_reduction_pct=25')
        path = '/api/pilot/sites/site-a121/runway' + query
        responses = []
        for _ in range(5):
            status, payload, headers, _raw = self.request(path)
            self.assertEqual(status, 200, payload)
            self.assertIsNone(headers.get('Set-Cookie'))
            self.assertEqual(payload['reading_id'], self.reading_id)
            self.assertIn('as_of', payload)
            responses.append(payload)
        first_without_as_of = {k: v for k, v in responses[0].items() if k != 'as_of'}
        for payload in responses[1:]:
            self.assertEqual({k: v for k, v in payload.items() if k != 'as_of'},
                             first_without_as_of)
            self.assertEqual(payload['runway'], responses[0]['runway'])
            self.assertEqual(payload['headline'], responses[0]['headline'])
            self.assertEqual(payload['options'], responses[0]['options'])
        # Repeated option application over HTTP does not compound values.
        for payload in responses:
            params = payload['options']['parameters']
            self.assertEqual(params['delivery_advance_hours'], 4.0)
            self.assertEqual(params['safety_buffer_hours'], 8.0)
            self.assertEqual(params['topup_litres'], 50000.0)
            self.assertEqual(params['target_runway_hours'], 60.0)
            self.assertEqual(params['burn_reduction_pct'], 25.0)
            self.assertEqual(option(payload, 'emergency_topup')['litres'], 50000.0)
            self.assertEqual(option(payload, 'emergency_topup')['hours_to_reserve'],
                             44.05)
            self.assertEqual(option(payload, 'reduce_burn')['modelled_burn_lph'],
                             3150.0)
            self.assertEqual(option(payload, 'reduce_burn')['hours_to_reserve'],
                             42.86)
            self.assertEqual(option(payload, 'bring_delivery_forward')
                             ['modelled_arrival_hours'], 6.0)
            self.assertEqual(option(payload, 'do_nothing')['hours_to_reserve'],
                             32.14)
        # Default-parameter requests are also repeat-identical (excluding as_of).
        default_payloads = []
        for _ in range(3):
            status, payload, headers, _raw = self.request(
                '/api/pilot/sites/site-a121/runway')
            self.assertEqual(status, 200, payload)
            self.assertIsNone(headers.get('Set-Cookie'))
            default_payloads.append(payload)
        reference = {k: v for k, v in default_payloads[0].items() if k != 'as_of'}
        for payload in default_payloads[1:]:
            self.assertEqual({k: v for k, v in payload.items() if k != 'as_of'},
                             reference)
            self.assertEqual(payload['options'], default_payloads[0]['options'])
        self.assertEqual(self.snapshot_state(), before)


if __name__ == '__main__':
    unittest.main()
