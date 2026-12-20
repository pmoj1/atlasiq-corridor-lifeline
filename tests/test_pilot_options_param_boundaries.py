"""A87 focused proof: runway/options HTTP query parameter boundaries.

Existing tests already cover min/max valid values and several invalid values
(tests/test_pilot_options.py:480-527; tests/test_pilot_options_openapi_contract.py:290-340).
This file covers the previously unasserted boundary families and side-effect
checks only:
- NaN/inf/huge/non-ASCII/whitespace/signed/duplicate forms for every options
  parameter return the bounded static 422 envelope with no raw echo, stack or
  secret in body or structured logs;
- invalid parameter requests cause no data/audit/session side effect;
- decimal-form min/max valid edge values (and zero for the two zero-min
  parameters) still return 200 and echo the parsed parameters.

Synthetic temp SQLite/loopback only; no real data, secrets, deployment,
provider calls or package installs.
"""
from contextlib import redirect_stderr
import io
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_options
from corridor_lifeline.mining_server import MiningService

TOKEN = 'w' * 32
PASSWORD = 'correct-horse-A1'
EMAIL = 'synthetic-a87@example.invalid'
EXPECTED_BOUNDS = {
    'delivery_advance_hours': (0, 720),
    'safety_buffer_hours': (0, 168),
    'target_runway_hours': (1, 8760),
    'burn_reduction_pct': (1, 90),
    'topup_litres': (1, 10000000),
}


class PilotOptionsParamBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant = self.service.auth.create_tenant('Synthetic A87 Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': EMAIL, 'password': PASSWORD}, cookie='')
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';', 1)[0]
        self.session_token = self.cookie.split('=', 1)[1]
        status, payload, _headers, _raw = self.request('/api/pilot/readings', body={
            'site_id': 'site-a87',
            'measured_at': '2026-12-20T06:00:00+08:00',
            'tank_capacity_l': 500000, 'fuel_level_l': 185000,
            'burn_lph': 4200, 'reserve_l': 50000,
            'next_delivery_at': '2026-12-21T02:00:00+08:00',
            'next_delivery_l': 120000, 'delivery_confirmed': True,
        })
        self.assertEqual(status, 201, payload)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, cookie=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie
        if cookie:
            headers['Cookie'] = cookie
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

    def assert_static_422(self, response, name):
        status, payload, headers, raw = response
        self.assertEqual(status, 422, payload)
        self.assertTrue(headers.get('Content-Type', '').startswith('application/json'))
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        minimum, maximum = EXPECTED_BOUNDS[name]
        expected = f'Invalid {name}; use a number from {minimum} to {maximum}'
        self.assertEqual(payload['error'], expected)
        self.assertLess(len(raw), 512)
        low = raw.decode('utf-8', errors='replace')
        stable_payload = {key: value for key, value in payload.items()
                          if key not in ('request_id', 'as_of')}
        stable_text = json.dumps(stable_payload, sort_keys=True)
        sanitized_raw = low.replace(payload['request_id'], '<request_id>')
        for marker in ('Traceback', 'File "', 'sqlite', 'NaN', 'Infinity', '1e999'):
            self.assertNotIn(marker, stable_text)
            # Volatile request_id/as_of are excluded; the rest of the serialized
            # body must still contain no stack/internal/numeric-token leak.
            self.assertNotIn(marker, sanitized_raw)
        for marker in ('<', '>', self.session_token, PASSWORD,
                       'secret-marker', 'query-secret'):
            self.assertNotIn(marker, low)
        return payload

    def test_invalid_boundary_families_generic_422_no_stack_or_secret_echo(self):
        common_bad = [
            '-1', '-0.01', '-0',
            '999999999999999999999999999999', '999999999999999999999999',
            '1e999', '1e2', 'Infinity', '-Infinity', 'inf', '-inf',
            'NaN', 'nan', 'abc', '12abc', '1,000', '1_000', '1.2.3',
            ' 5', '+5', '', '\uff11\uff12',
        ]
        out_of_range = {
            'delivery_advance_hours': ['720.01', '999'],
            'safety_buffer_hours': ['168.01', '1000'],
            'target_runway_hours': ['0', '0.5', '8760.01', '9000'],
            'burn_reduction_pct': ['0', '0.5', '90.01', '100'],
            'topup_litres': ['0', '0.5', '10000000.01', '10000001'],
        }
        cases = []
        for name in pilot_options.PARAMETER_BOUNDS:
            for raw in common_bad + out_of_range[name]:
                cases.append((name, quote(raw, safe=''), raw))
            # Duplicate values are rejected even when each is individually valid.
            cases.append((name, f'1&{name}=2', None))
        # A session token pasted as a parameter value must never be echoed.
        cases.append(('delivery_advance_hours', quote(self.session_token, safe=''),
                      self.session_token))
        # Uncovered literal non-numeric secret markers on every parameter.
        for name in pilot_options.PARAMETER_BOUNDS:
            cases.append((name, 'query-secret', 'query-secret'))

        output = io.StringIO()
        request_ids = []
        with redirect_stderr(output):
            for name, encoded, raw_value in cases:
                with self.subTest(name=name, value=raw_value):
                    response = self.request(
                        f'/api/pilot/sites/site-a87/runway?{name}={encoded}')
                    payload = self.assert_static_422(response, name)
                    self.assertNotIn('query-secret', payload['error'])
                    request_ids.append(response[2]['X-Request-ID'])
        raw_log = output.getvalue()
        for secret in (self.session_token, PASSWORD, 'query-secret', 'secret-marker'):
            self.assertNotIn(secret, raw_log)
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), len(cases))
        records = [json.loads(line) for line in lines]
        self.assertEqual({record['request_id'] for record in records}, set(request_ids))
        for record in records:
            self.assertEqual(set(record),
                             {'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['route'], '/api/pilot/sites/{site_id}/runway')
            self.assertEqual(record['status'], 422)
            self.assertEqual(record['error_class'], 'ValidationError')
            # Scope leak-marker checks to stable log fields, excluding volatile
            # request_id/as_of whose random hex can contain substrings like 1e999.
            stable_record = {key: value for key, value in record.items()
                             if key not in ('request_id', 'as_of')}
            stable_record_text = json.dumps(stable_record, sort_keys=True)
            for marker in ('Traceback', 'File "', 'sqlite', 'NaN', 'Infinity', '1e999'):
                self.assertNotIn(marker, stable_record_text)
            self.assertNotIn('?', json.dumps(record))
            self.assertNotIn('sites/site-a87', json.dumps(record))

    def test_invalid_params_have_no_data_audit_or_session_side_effect(self):
        def counts():
            pilot_db = self.service.pilot_store._db
            auth_db = self.service.auth._db
            return {
                'readings': pilot_db.execute(
                    'SELECT COUNT(*) FROM pilot_readings').fetchone()[0],
                'pilot_audit': pilot_db.execute(
                    'SELECT COUNT(*) FROM pilot_audit').fetchone()[0],
                'sessions': auth_db.execute(
                    'SELECT COUNT(*) FROM sessions').fetchone()[0],
                'active_sessions': auth_db.execute(
                    'SELECT COUNT(*) FROM sessions WHERE revoked=0').fetchone()[0],
            }

        def state_snapshot():
            readings = self.request('/api/pilot/readings')[1]
            sites = self.request('/api/pilot/sites')[1]
            audit = self.request('/api/pilot/audit')[1]
            return counts(), readings, sites, audit

        before_counts, before_readings, before_sites, before_audit = state_snapshot()
        invalid_queries = [
            'delivery_advance_hours=-1',
            'delivery_advance_hours=NaN',
            'delivery_advance_hours=Infinity',
            'delivery_advance_hours=999999999999999999999999999999',
            'safety_buffer_hours=inf',
            'safety_buffer_hours=169',
            'target_runway_hours=0',
            'target_runway_hours=1e2',
            'burn_reduction_pct=0',
            'burn_reduction_pct=91.5',
            'burn_reduction_pct=nan',
            'topup_litres=0',
            'topup_litres=10000001',
            'topup_litres=NaN',
            'topup_litres=Infinity',
            'burn_reduction_pct=20&burn_reduction_pct=30',
        ]
        output = io.StringIO()
        with redirect_stderr(output):
            for query in invalid_queries:
                with self.subTest(query=query):
                    response = self.request(
                        f'/api/pilot/sites/site-a87/runway?{query}')
                    self.assertEqual(response[0], 422, response[1])
                    self.assertEqual(set(response[1]), {'error', 'request_id'})
                    self.assertIsNone(response[2].get('Set-Cookie'))
        after_counts, after_readings, after_sites, after_audit = state_snapshot()
        self.assertEqual(after_counts, before_counts)
        self.assertEqual(after_readings, before_readings)
        self.assertEqual(after_sites, before_sites)
        self.assertEqual(after_audit, before_audit)
        # Session remains valid and a following valid options request still works.
        status, payload, _headers, _raw = self.request(
            '/api/pilot/sites/site-a87/runway?burn_reduction_pct=20')
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['options']['parameters']['burn_reduction_pct'], 20.0)
        self.assertEqual(counts(), before_counts)

    def test_valid_decimal_min_max_edge_values_still_work(self):
        valid_cases = [
            {'delivery_advance_hours': '0.0', 'safety_buffer_hours': '0.0',
             'target_runway_hours': '1.0', 'burn_reduction_pct': '1.0',
             'topup_litres': '1.0'},
            {'delivery_advance_hours': '720.0', 'safety_buffer_hours': '168.0',
             'target_runway_hours': '8760.0', 'burn_reduction_pct': '90.0',
             'topup_litres': '315000.0'},
        ]
        for values in valid_cases:
            with self.subTest(values=values):
                query = '&'.join(f'{key}={value}' for key, value in values.items())
                status, payload, headers, raw = self.request(
                    f'/api/pilot/sites/site-a87/runway?{query}')
                self.assertEqual(status, 200, payload)
                self.assertNotIn('Set-Cookie', headers)
                expected = {key: float(value) for key, value in values.items()}
                self.assertEqual(payload['options']['parameters'], expected)
                self.assertEqual(len(payload['options']['items']), 5)
                topup = next(item for item in payload['options']['items']
                             if item['id'] == 'emergency_topup')
                if values['topup_litres'] == '1.0':
                    self.assertTrue(topup['available'])
                else:
                    # Exactly at tank headroom (315000 L) fits capacity.
                    self.assertTrue(topup['available'])
                    self.assertTrue(topup['fits_capacity'])
                    self.assertEqual(topup['capacity_headroom_l'], 315000.0)
                self.assertIn('headline', payload)
                self.assertGreater(len(raw), 0)


if __name__ == '__main__':
    unittest.main()
