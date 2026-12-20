"""A113 focused proof: pilot tank capacity/capacity-headroom boundaries.

Audit summary (covered elsewhere, not duplicated here):
- Pilot has no separate site create/update/rename/archive API; sites are
  implicit from validated readings and wrong site methods return generic
  bounded errors with no side effects (``tests/test_pilot_site_lifecycle.py:108-148``).
- Capacity validation is positive/finite ``tank_capacity_l`` with
  ``fuel_level_l <= tank_capacity_l`` and ``reserve_l < tank_capacity_l``
  (``corridor_lifeline/fuel_ingestion.py:122-137``); readings above capacity
  and reserve >= capacity are already rejected manually/CSV/unit with atomic
  zero-row behavior (``tests/test_pilot_http.py:345-365``,
  ``tests/test_backend_contract.py:688-711,752-780``,
  ``tests/test_fuel_ingestion.py:34-38``,
  ``tests/test_pilot_reserve_threshold.py:284-294``). Pure runway returns
  explicit unknown for invalid capacity bounds
  (``tests/test_ingestion_runway_integrity.py:64-89``); options accept existing
  positive headroom cases (``tests/test_pilot_options.py:188-241``,
  ``tests/test_pilot_options_param_boundaries.py:230-259``).

This file covers the remaining uncovered HTTP/options boundaries only, with
synthetic temp SQLite/loopback:
- zero/negative capacity, NaN/inf strings, 1e309 numeric overflow, and an
  above-capacity row rejected atomically through manual JSON and mixed CSV
  with bounded generic 422 envelopes and no row/site/audit leakage;
- huge finite capacities (1e308 and max float) accepted with finite deterministic
  runway/options JSON and no invented extension/inf/NaN;
- top-up headroom exactly zero (capacity == fuel level): supplied or target
  top-up beyond zero headroom is ``capacity_exceeded`` with no numeric hours,
  while an already-met target yields 0 L / 0 h gained and no invented data;
- tenant/site capacity isolation including rejected capacity writes not altering
  existing readings or another tenant's same-named site.

Synthetic/local only; no production changes, secrets, deployment, provider
calls, package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
import math
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService

TOKEN = 'c' * 32
PASSWORD_A = 'correct-horse-A113-a'
PASSWORD_B = 'correct-horse-A113-b'
EMAIL_A = 'synthetic-a113-a@example.invalid'
EMAIL_B = 'synthetic-a113-b@example.invalid'


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotCapacityTankBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.measured = (datetime.now(timezone.utc)
                         - timedelta(hours=1)).isoformat()
        self.tenant_a = self.service.auth.create_tenant('Synthetic A113 Operator A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A113 Operator B')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        self.cookie_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b = self.login(EMAIL_B, PASSWORD_B)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, raw=None, cookie='', content_type=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw if isinstance(raw, bytes) else raw.encode('utf-8')
            headers['Content-Type'] = content_type or 'application/json'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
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

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def reading_body(self, site_id, *, capacity=500000, level=185000,
                     burn=4200, reserve=50000, **overrides):
        body = {
            'site_id': site_id,
            'measured_at': self.measured,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }
        body.update(overrides)
        return body

    def add_reading(self, cookie, site_id, **kwargs):
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=cookie,
            body=self.reading_body(site_id, **kwargs))
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def runway(self, cookie, site_id, query=''):
        suffix = ('?' + query) if query else ''
        return self.request(f'/api/pilot/sites/{site_id}/runway{suffix}',
                            cookie=cookie)

    def assert_all_finite(self, value):
        if isinstance(value, bool) or value is None or isinstance(value, str):
            return
        if isinstance(value, (int, float)):
            self.assertTrue(math.isfinite(value), value)
            return
        if isinstance(value, dict):
            for item in value.values():
                self.assert_all_finite(item)
            return
        if isinstance(value, list):
            for item in value:
                self.assert_all_finite(item)

    def test_invalid_capacity_manual_and_csv_atomic_bounded_generic_422(self):
        manual_cases = [
            ('site-cap-zero', 0, 185000, 'tank_capacity_l must be positive'),
            ('site-cap-negative', -1, 185000, 'tank_capacity_l must be positive'),
            ('site-cap-negative-zero', -0.0, 185000,
             'tank_capacity_l must be positive'),
            ('site-cap-nan-string', 'nan', 185000,
             'tank_capacity_l must be positive'),
            ('site-cap-inf-string', 'Infinity', 185000,
             'tank_capacity_l must be positive'),
            ('site-above-cap', 500000, 600000,
             'fuel_level_l cannot be more than tank_capacity_l'),
        ]
        for site_id, capacity, level, expected_error in manual_cases:
            with self.subTest(site=site_id, capacity=capacity):
                status, payload, headers, raw = self.request(
                    '/api/pilot/readings', cookie=self.cookie_a,
                    body=self.reading_body(site_id, capacity=capacity, level=level))
                self.assertEqual(status, 422, payload)
                self.assertEqual(set(payload), {'error', 'errors', 'request_id'})
                self.assertEqual(payload['error'], 'Reading validation failed')
                self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
                self.assertIsNone(headers.get('Set-Cookie'))
                self.assertIn(expected_error, payload['errors'])
                raw_text = raw.decode('utf-8')
                self.assertLess(len(raw_text), 2048)
                self.assertNotIn(site_id, raw_text)
                for marker in ('Traceback', 'sqlite', '<'):
                    self.assertNotIn(marker, raw_text)

        # JSON numeric overflow literal 1e309 becomes non-finite and is
        # rejected through the same bounded validation envelope.
        overflow_body = (
            '{"site_id":"site-cap-overflow","measured_at":"' + self.measured
            + '","tank_capacity_l":1e309,"fuel_level_l":185000,'
            '"burn_lph":4200,"reserve_l":50000}')
        status, payload, headers, raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a, raw=overflow_body,
            content_type='application/json')
        self.assertEqual(status, 422, payload)
        self.assertEqual(set(payload), {'error', 'errors', 'request_id'})
        self.assertEqual(payload['error'], 'Reading validation failed')
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertIn('tank_capacity_l must be positive', payload['errors'])
        raw_text = raw.decode('utf-8')
        self.assertLess(len(raw_text), 2048)
        self.assertNotIn('site-cap-overflow', raw_text)

        # Nothing from any invalid manual request created a reading or site.
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])

        # Mixed valid + invalid-capacity CSV is all-or-nothing with row errors
        # for zero/negative/overflow/above-capacity rows; valid row is not stored.
        header = ','.join(TEMPLATE_HEADER)

        def csv_row(site_id, capacity='500000', level='185000'):
            return ','.join([site_id, self.measured, str(capacity), str(level),
                             '4200', '50000', '', '', ''])

        text = '\n'.join([
            header,
            csv_row('site-csv-valid'),
            csv_row('site-csv-zero', capacity='0'),
            csv_row('site-csv-negative', capacity='-1'),
            csv_row('site-csv-overflow', capacity='1e309'),
            csv_row('site-csv-above', level='600000'),
        ]) + '\n'
        status, payload, headers, raw = self.request(
            '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=text.encode('utf-8'), content_type='text/csv')
        self.assertEqual(status, 422, payload)
        self.assertEqual(set(payload),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(payload['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertEqual([item['row'] for item in payload['row_errors']],
                         [3, 4, 5, 6])
        for item in payload['row_errors'][:3]:
            self.assertIn('tank_capacity_l must be positive',
                          ' '.join(item['errors']))
        self.assertIn('fuel_level_l cannot be more than tank_capacity_l',
                      ' '.join(payload['row_errors'][3]['errors']))
        raw_text = raw.decode('utf-8')
        for site_id in ('site-csv-valid', 'site-csv-zero', 'site-csv-negative',
                        'site-csv-overflow', 'site-csv-above'):
            self.assertNotIn(site_id, raw_text)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        audit_blob = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_a, limit=500))
        for raw_value in ('site-csv-valid', 'site-cap-zero', 'site-cap-overflow'):
            self.assertNotIn(raw_value, audit_blob)

    def test_huge_finite_capacity_accepted_bounded_finite_deterministic(self):
        for index, capacity in enumerate((1e308, 1.7976931348623157e308)):
            with self.subTest(capacity=capacity):
                site_id = f'site-huge-capacity-{index}'
                reading = self.add_reading(
                    self.cookie_a, site_id, capacity=capacity)
                self.assertEqual(reading['tank_capacity_l'], float(capacity))
                self.assertTrue(math.isfinite(reading['tank_capacity_l']))
                self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
                self.assertEqual(reading['runway']['hours_to_empty'], 44.05)
                self.assertFalse(reading['runway']['already_below_reserve'])
                self.assertEqual(reading['tenant_id'], self.tenant_a)

                status, payload, headers, raw = self.runway(
                    self.cookie_a, site_id)
                self.assertEqual(status, 200, payload)
                self.assertIsNone(headers.get('Set-Cookie'))
                self.assertEqual(payload['tenant_id'], self.tenant_a)
                self.assertEqual(payload['reading_id'], reading['id'])
                self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
                self.assertEqual(payload['runway']['hours_to_empty'], 44.05)
                self.assertEqual(payload['options']['baseline']['hours_to_reserve'],
                                 32.14)
                do_nothing = option(payload, 'do_nothing')
                self.assertEqual(do_nothing['hours_to_reserve'], 32.14)
                self.assertEqual(do_nothing['hours_gained'], 0.0)

                topup = option(payload, 'emergency_topup')
                self.assertTrue(topup['available'])
                self.assertEqual(topup['status'], 'modelled')
                self.assertEqual(topup['litres_source'], 'computed_for_target')
                self.assertEqual(topup['litres'], 66600.0)
                self.assertEqual(topup['litres_needed_for_target'], 66600.0)
                self.assertTrue(topup['fits_capacity'])
                self.assertTrue(topup['target_fits_capacity'])
                self.assertEqual(topup['excess_litres'], 0.0)
                self.assertEqual(topup['capacity_headroom_l'],
                                 round(float(capacity) - 185000.0, 2))
                self.assertTrue(math.isfinite(topup['capacity_headroom_l']))
                self.assertEqual(topup['hours_to_reserve'], 48.0)
                self.assertEqual(topup['hours_gained'], 15.86)
                self.assertFalse(topup['target_already_met'])

                raw_text = raw.decode('utf-8')
                self.assertLess(len(raw_text), 30000)
                for marker in ('Infinity', 'NaN', 'Traceback', 'sqlite'):
                    self.assertNotIn(marker, raw_text)
                self.assert_all_finite(payload)
                self.assertTrue(json.dumps(payload, allow_nan=False))

    def test_topup_headroom_exactly_zero_no_invented_extension(self):
        reading = self.add_reading(
            self.cookie_a, 'site-zero-headroom', capacity=185000, level=185000,
            reserve=50000, burn=4200)
        self.assertTrue(math.isfinite(reading['tank_capacity_l']))
        self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(reading['runway']['hours_to_empty'], 44.05)

        # Default target needs 66600 L but capacity == fuel level -> headroom 0.
        status, payload, headers, raw = self.runway(
            self.cookie_a, 'site-zero-headroom')
        self.assertEqual(status, 200, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'], 32.14)
        topup = option(payload, 'emergency_topup')
        self.assertFalse(topup['available'])
        self.assertEqual(topup['status'], 'capacity_exceeded')
        self.assertEqual(topup['capacity_headroom_l'], 0.0)
        self.assertEqual(topup['litres'], 66600.0)
        self.assertEqual(topup['excess_litres'], 66600.0)
        self.assertFalse(topup['fits_capacity'])
        self.assertEqual(topup['litres_needed_for_target'], 66600.0)
        self.assertFalse(topup['target_already_met'])
        self.assertFalse(topup['target_fits_capacity'])
        for field in ('hours_to_reserve', 'hours_gained', 'new_reserve_breach_at'):
            self.assertIsNone(topup[field])
        self.assertIn('exceeds tank headroom 0 L by 66600 L (not modelled)',
                      topup['summary'])
        self.assertTrue(any('does not fit tank capacity' in item
                            for item in topup['data_still_needed']))
        self.assertTrue(any('split deliveries are not modelled' in item
                            for item in topup['data_still_needed']))
        self.assertNotIn('"hours_gained": -', raw.decode('utf-8'))
        self.assert_all_finite(payload)
        self.assertTrue(json.dumps(payload, allow_nan=False))

        # Supplied top-up at the minimum allowed query value (1 L) still
        # exceeds zero headroom; no numeric extension is invented.
        status, supplied, _headers, _raw = self.runway(
            self.cookie_a, 'site-zero-headroom', 'topup_litres=1')
        self.assertEqual(status, 200, supplied)
        supplied_topup = option(supplied, 'emergency_topup')
        self.assertFalse(supplied_topup['available'])
        self.assertEqual(supplied_topup['status'], 'capacity_exceeded')
        self.assertEqual(supplied_topup['capacity_headroom_l'], 0.0)
        self.assertEqual(supplied_topup['litres'], 1.0)
        self.assertEqual(supplied_topup['excess_litres'], 1.0)
        self.assertFalse(supplied_topup['fits_capacity'])
        for field in ('hours_to_reserve', 'hours_gained', 'new_reserve_breach_at'):
            self.assertIsNone(supplied_topup[field])
        self.assertIn('exceeds tank headroom 0 L by 1 L (not modelled)',
                      supplied_topup['summary'])
        self.assertEqual(supplied['options']['baseline']['hours_to_reserve'],
                         32.14)

        # A target already met at measurement needs 0 L: fits zero headroom
        # exactly, remains at the baseline 32.14 h with 0.0 h gained.
        status, met, _headers, _raw = self.runway(
            self.cookie_a, 'site-zero-headroom', 'target_runway_hours=1')
        self.assertEqual(status, 200, met)
        met_topup = option(met, 'emergency_topup')
        self.assertTrue(met_topup['available'])
        self.assertEqual(met_topup['status'], 'modelled')
        self.assertEqual(met_topup['capacity_headroom_l'], 0.0)
        self.assertEqual(met_topup['litres'], 0.0)
        self.assertEqual(met_topup['litres_source'], 'computed_for_target')
        self.assertTrue(met_topup['fits_capacity'])
        self.assertEqual(met_topup['excess_litres'], 0.0)
        self.assertEqual(met_topup['litres_needed_for_target'], 0.0)
        self.assertTrue(met_topup['target_already_met'])
        self.assertTrue(met_topup['target_fits_capacity'])
        self.assertEqual(met_topup['hours_to_reserve'], 32.14)
        self.assertEqual(met_topup['hours_gained'], 0.0)
        self.assertEqual(
            met_topup['new_reserve_breach_at'],
            met['options']['baseline']['reserve_breach_at'])
        self.assertIn('top up 0 L: target 1 h from measurement is already met',
                      met_topup['summary'])
        self.assert_all_finite(met)
        self.assertTrue(json.dumps(met, allow_nan=False))

    def test_capacity_boundaries_isolated_across_tenant_and_site(self):
        a_shared = self.add_reading(
            self.cookie_a, 'site-shared', capacity=185000, level=185000)
        b_shared = self.add_reading(
            self.cookie_b, 'site-shared', capacity=500000, level=185000)
        a_other = self.add_reading(
            self.cookie_a, 'site-other', capacity=500000, level=185000)

        status, a_payload, _headers, _raw = self.runway(
            self.cookie_a, 'site-shared', 'topup_litres=315000')
        self.assertEqual(status, 200, a_payload)
        self.assertEqual(a_payload['tenant_id'], self.tenant_a)
        self.assertEqual(a_payload['reading_id'], a_shared['id'])
        a_topup = option(a_payload, 'emergency_topup')
        self.assertFalse(a_topup['available'])
        self.assertEqual(a_topup['status'], 'capacity_exceeded')
        self.assertEqual(a_topup['capacity_headroom_l'], 0.0)
        self.assertEqual(a_topup['excess_litres'], 315000.0)
        self.assertIsNone(a_topup['hours_to_reserve'])
        self.assertIsNone(a_topup['hours_gained'])
        self.assertNotIn(self.tenant_b, json.dumps(a_payload))
        self.assertNotIn('"capacity_headroom_l": 315000.0', json.dumps(a_payload))

        status, b_payload, _headers, _raw = self.runway(
            self.cookie_b, 'site-shared', 'topup_litres=315000')
        self.assertEqual(status, 200, b_payload)
        self.assertEqual(b_payload['tenant_id'], self.tenant_b)
        self.assertEqual(b_payload['reading_id'], b_shared['id'])
        b_topup = option(b_payload, 'emergency_topup')
        self.assertTrue(b_topup['available'])
        self.assertEqual(b_topup['status'], 'modelled')
        self.assertEqual(b_topup['capacity_headroom_l'], 315000.0)
        self.assertTrue(b_topup['fits_capacity'])
        self.assertEqual(b_topup['excess_litres'], 0.0)
        self.assertEqual(b_topup['hours_to_reserve'], 107.14)
        self.assertEqual(b_topup['hours_gained'], 75.0)
        self.assertNotIn(self.tenant_a, json.dumps(b_payload))

        # Same tenant: another site with headroom 315000 is independent, and
        # re-reading the zero-headroom site after B/A other-site actions matches.
        status, other_payload, _headers, _raw = self.runway(
            self.cookie_a, 'site-other', 'topup_litres=315000')
        self.assertEqual(status, 200, other_payload)
        self.assertEqual(other_payload['tenant_id'], self.tenant_a)
        self.assertEqual(other_payload['reading_id'], a_other['id'])
        other_topup = option(other_payload, 'emergency_topup')
        self.assertTrue(other_topup['available'])
        self.assertEqual(other_topup['capacity_headroom_l'], 315000.0)
        self.assertEqual(other_topup['hours_to_reserve'], 107.14)
        self.assertEqual(other_topup['hours_gained'], 75.0)

        status, a_again, _headers, _raw = self.runway(
            self.cookie_a, 'site-shared', 'topup_litres=315000')
        self.assertEqual(status, 200, a_again)
        self.assertEqual(
            {k: v for k, v in a_again.items() if k != 'as_of'},
            {k: v for k, v in a_payload.items() if k != 'as_of'})

        # A rejected invalid capacity write cannot change A's existing reading
        # or B's same-named site.
        before_a = self.service.pilot_store.list_readings(
            self.tenant_a, limit=500)
        before_b = self.service.pilot_store.list_readings(
            self.tenant_b, limit=500)
        status, rejected, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body('site-shared', capacity=0))
        self.assertEqual(status, 422, rejected)
        self.assertEqual(rejected['error'], 'Reading validation failed')
        self.assertIn('tank_capacity_l must be positive', rejected['errors'])
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_a, limit=500), before_a)
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_b, limit=500), before_b)
        status, a_after, _headers, _raw = self.runway(
            self.cookie_a, 'site-shared', 'topup_litres=315000')
        self.assertEqual(status, 200, a_after)
        self.assertEqual(a_after['reading_id'], a_shared['id'])
        self.assertEqual(option(a_after, 'emergency_topup')['status'],
                         'capacity_exceeded')
        self.assertTrue(json.dumps(a_after, allow_nan=False))


if __name__ == '__main__':
    unittest.main()
