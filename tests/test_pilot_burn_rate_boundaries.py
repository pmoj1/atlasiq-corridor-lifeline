"""A100 focused proof: pilot zero/extreme burn-rate runway/options boundaries.

Existing coverage already proves pure zero/negative/missing burn -> unknown
options, basic ingestion rejection of zero/inf/subnormal burn, A96 higher-burn
arithmetic and tenant/site burn isolation. This file covers the previously
unasserted HTTP integration boundaries only:
- zero, negative, non-finite-string, invalid and subnormal burn rejected
  atomically at manual HTTP and CSV ingestion;
- accepted near-zero burn yields finite runway/options or explicit
  out-of-range option status, never negative/infinite/NaN invented values;
- extremely high but finite burn (up to float max) returns a valid finite
  runway/options JSON response (no inf/NaN/500) and honest capacity/out-of-range
  top-up status.

Synthetic temp SQLite/loopback only; no real data, secrets, deployment,
provider calls or package installs.
"""
from datetime import datetime, timedelta, timezone
import json
import math
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

TOKEN = 'q' * 32
PASSWORD = 'correct-horse-A1'
EMAIL = 'synthetic-a100@example.invalid'


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotBurnRateBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.measured = (
            datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.cookie = ''
        self.tenant = self.service.auth.create_tenant('Synthetic A100 Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': EMAIL, 'password': PASSWORD})
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';', 1)[0]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, raw=None, content_type=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if self.cookie:
            headers['Cookie'] = self.cookie
        data = None
        if raw is not None:
            data = raw
            headers['Content-Type'] = content_type or 'text/csv; charset=utf-8'
        elif body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_body = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw_body), resp.headers, raw_body
        return resp.status, raw_body, resp.headers, raw_body

    def reading_body(self, site_id, burn_lph):
        return {
            'site_id': site_id,
            'measured_at': self.measured,
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': burn_lph,
            'reserve_l': 50000,
        }

    def assert_finite_json_numbers(self, value, path='root'):
        if isinstance(value, bool) or value is None or isinstance(value, str):
            return
        if isinstance(value, (int, float)):
            self.assertTrue(math.isfinite(value), f'non-finite {path}: {value!r}')
            return
        if isinstance(value, list):
            for index, item in enumerate(value):
                self.assert_finite_json_numbers(item, f'{path}[{index}]')
            return
        if isinstance(value, dict):
            for key, item in value.items():
                self.assert_finite_json_numbers(item, f'{path}.{key}')
            return
        self.fail(f'unexpected JSON type at {path}: {type(value)!r}')

    def runway(self, site_id, query=''):
        suffix = ('?' + query) if query else ''
        return self.request(f'/api/pilot/sites/{site_id}/runway{suffix}')

    def test_invalid_burn_inputs_rejected_atomically_manual_and_csv(self):
        invalid_values = [
            (0, 'burn_lph must be positive'),
            (-1, 'burn_lph must be positive'),
            (-4200, 'burn_lph must be positive'),
            ('NaN', 'burn_lph must be positive'),
            ('Infinity', 'burn_lph must be positive'),
            ('-Infinity', 'burn_lph must be positive'),
            ('nan', 'burn_lph must be positive'),
            ('inf', 'burn_lph must be positive'),
            ('abc', 'burn_lph must be a number'),
            ('', 'burn_lph is missing'),
            (None, 'burn_lph is missing'),
            (True, 'burn_lph must be a scalar reading value'),
            (5e-324, 'out-of-range runway'),
        ]
        for index, (burn, expected_fragment) in enumerate(invalid_values):
            with self.subTest(burn=burn):
                status, payload, headers, raw = self.request(
                    '/api/pilot/readings',
                    body=self.reading_body(f'site-invalid-{index}', burn))
                self.assertEqual(status, 422, payload)
                self.assertEqual(payload['error'], 'Reading validation failed')
                self.assertIn(expected_fragment, json.dumps(payload['errors']))
                self.assertEqual(set(payload), {'error', 'errors', 'request_id'})
                self.assertEqual(payload['request_id'], headers['X-Request-ID'])
                self.assertIsNone(headers.get('Set-Cookie'))
                for marker in ('Traceback', 'File "', self.cookie):
                    self.assertNotIn(marker, raw.decode('utf-8', 'replace'))
        # Nothing invalid was stored.
        status, sites, _headers, _raw = self.request('/api/pilot/sites')
        self.assertEqual(status, 200)
        self.assertEqual(sites['items'], [])

        # CSV import rejects invalid burn rows atomically with no partial rows.
        header = 'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed'
        for index, (burn, expected_fragment) in enumerate([
                ('0', 'burn_lph must be positive'),
                ('-1', 'burn_lph must be positive'),
                ('NaN', 'burn_lph must be positive'),
                ('inf', 'burn_lph must be positive'),
                ('abc', 'burn_lph must be a number'),
                ('5e-324', 'out-of-range runway')]):
            with self.subTest(csv_burn=burn):
                text = (header + '\n'
                        f'csv-invalid-{index},{self.measured},500000,185000,'
                        f'{burn},50000,,,\n').encode('utf-8')
                status, payload, headers, _raw = self.request(
                    '/api/pilot/readings/import', raw=text)
                self.assertEqual(status, 422, payload)
                self.assertEqual(payload['error'],
                                 'CSV contains row errors; no rows imported')
                self.assertEqual(payload['imported'], 0)
                self.assertIn(expected_fragment,
                              json.dumps(payload['row_errors']))
                self.assertIsNone(headers.get('Set-Cookie'))
        status, sites, _headers, _raw = self.request('/api/pilot/sites')
        self.assertEqual(status, 200)
        self.assertEqual(sites['items'], [])

    def test_near_zero_burn_finite_or_explicit_out_of_range_only(self):
        # Accepted near-zero burn: huge but finite runway/options, valid JSON.
        status, created, _headers, _raw = self.request(
            '/api/pilot/readings',
            body=self.reading_body('site-near-zero', 1e-100))
        self.assertEqual(status, 201, created)
        status, payload, headers, raw = self.runway('site-near-zero')
        self.assertEqual(status, 200, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assert_finite_json_numbers(payload)
        self.assertTrue(json.dumps(payload, allow_nan=False))
        self.assertGreater(payload['runway']['hours_to_reserve'], 0.0)
        self.assertTrue(math.isfinite(payload['runway']['hours_to_reserve']))
        self.assertTrue(math.isfinite(payload['runway']['hours_to_empty']))
        self.assertEqual(payload['runway']['assumptions']['burn_lph'], 1e-100)
        baseline = option(payload, 'do_nothing')
        self.assertEqual(baseline['hours_to_reserve'],
                         payload['runway']['hours_to_reserve'])
        topup = option(payload, 'emergency_topup')
        self.assertEqual(topup['status'], 'modelled')
        self.assertEqual(topup['litres_needed_for_target'], 0.0)
        self.assertTrue(topup['target_already_met'])
        for entry in payload['options']['items']:
            for field in ('hours_to_reserve', 'hours_gained'):
                if entry[field] is not None:
                    self.assertTrue(math.isfinite(entry[field]), (entry['id'], field))
        for token in ('Infinity', 'NaN'):
            self.assertNotIn(token, raw.decode('utf-8'))

        # Smallest accepted finite runway near float min: finite default options,
        # but a large valid top-up can overflow hours -> explicit out_of_range
        # (no numeric gain/breach invented), still valid 200 JSON.
        status, created_small, _headers, _raw = self.request(
            '/api/pilot/readings',
            body=self.reading_body('site-near-min', 2e-303))
        self.assertEqual(status, 201, created_small)
        self.assertTrue(math.isfinite(
            created_small['reading']['runway']['hours_to_reserve']))
        status, payload_small, _headers, raw_small = self.runway(
            'site-near-min', 'topup_litres=315000')
        self.assertEqual(status, 200, payload_small)
        self.assert_finite_json_numbers(payload_small)
        self.assertTrue(json.dumps(payload_small, allow_nan=False))
        small_topup = option(payload_small, 'emergency_topup')
        self.assertFalse(small_topup['available'])
        self.assertEqual(small_topup['status'], 'out_of_range')
        self.assertIsNone(small_topup['hours_to_reserve'])
        self.assertIsNone(small_topup['hours_gained'])
        self.assertIsNone(small_topup['new_reserve_breach_at'])
        self.assertIn('calculation out of range', small_topup['summary'])
        self.assertNotIn('inf', small_topup['summary'].lower())
        self.assertGreater(payload_small['runway']['hours_to_reserve'], 0.0)
        self.assertTrue(math.isfinite(
            payload_small['runway']['hours_to_reserve']))

    def test_extreme_high_burn_returns_finite_200_json_no_inf_nan(self):
        cases = [1e9, 1e15, 1e100, 1e308, 1.7976931348623157e308]
        for index, burn in enumerate(cases):
            site_id = f'site-high-burn-{index}'
            with self.subTest(burn=burn):
                status, created, _headers, _raw = self.request(
                    '/api/pilot/readings',
                    body=self.reading_body(site_id, burn))
                self.assertEqual(status, 201, created)
                self.assertEqual(
                    created['reading']['runway']['hours_to_reserve'], 0.0)
                status, payload, headers, raw = self.runway(site_id)
                self.assertEqual(status, 200, payload)
                self.assertIsNone(headers.get('Set-Cookie'))
                self.assert_finite_json_numbers(payload)
                self.assertTrue(json.dumps(payload, allow_nan=False))
                self.assertEqual(payload['runway']['hours_to_reserve'], 0.0)
                self.assertEqual(payload['runway']['hours_to_empty'], 0.0)
                self.assertFalse(payload['runway']['already_below_reserve'])
                self.assertEqual(payload['runway']['assumptions']['burn_lph'],
                                 float(burn))
                self.assertEqual(payload['options']['baseline']['hours_to_reserve'],
                                 0.0)
                self.assertEqual(option(payload, 'do_nothing')['hours_to_reserve'],
                                 0.0)
                self.assertEqual(option(payload, 'do_nothing')['hours_gained'], 0.0)
                reduce_burn = option(payload, 'reduce_burn')
                self.assertTrue(reduce_burn['available'])
                self.assertEqual(reduce_burn['hours_to_reserve'], 0.0)
                self.assertEqual(reduce_burn['hours_gained'], 0.0)
                self.assertTrue(math.isfinite(reduce_burn['modelled_burn_lph']))
                topup = option(payload, 'emergency_topup')
                self.assertFalse(topup['available'])
                if burn <= 1e100:
                    self.assertEqual(topup['status'], 'capacity_exceeded')
                    self.assertTrue(math.isfinite(topup['litres']))
                    self.assertTrue(math.isfinite(
                        topup['litres_needed_for_target']))
                    self.assertGreater(topup['excess_litres'], 0.0)
                else:
                    self.assertEqual(topup['status'], 'out_of_range')
                    self.assertNotIn('litres', topup)
                    self.assertNotIn('litres_needed_for_target', topup)
                self.assertIsNone(topup['hours_to_reserve'])
                self.assertIsNone(topup['hours_gained'])
                self.assertIsNone(topup['new_reserve_breach_at'])
                self.assertIn('Options: ', payload['headline'])
                self.assertTrue(payload['headline'].startswith(
                    '0.0 hours of fuel left before reserve (from reading at '))
                text = raw.decode('utf-8')
                for token in ('Infinity', 'NaN', 'inf L'):
                    self.assertNotIn(token, text)
                # A valid supplied top-up still works at extreme high burn.
                status, supplied, _headers, supplied_raw = self.runway(
                    site_id, 'topup_litres=315000')
                self.assertEqual(status, 200, supplied)
                self.assert_finite_json_numbers(supplied)
                supplied_topup = option(supplied, 'emergency_topup')
                self.assertTrue(supplied_topup['available'])
                self.assertEqual(supplied_topup['status'], 'modelled')
                self.assertEqual(supplied_topup['hours_to_reserve'], 0.0)
                self.assertEqual(supplied_topup['hours_gained'], 0.0)
                self.assertNotIn('Infinity', supplied_raw.decode('utf-8'))
                self.assertNotIn('NaN', supplied_raw.decode('utf-8'))


if __name__ == '__main__':
    unittest.main()
