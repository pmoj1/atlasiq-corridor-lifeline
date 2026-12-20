"""A99 focused proof: pilot reserve-threshold runway/options boundaries.

Existing tests cover pure runway/options below-reserve arithmetic. This file
covers the previously unasserted HTTP integration boundaries only:
- hours to reserve is exactly 0.0 at and below reserve, never negative;
- when already below reserve, headline/options urgency is explicit and only
  an emergency top-up can restore reserve headroom (delivery/burn options are
  zero-gain or unavailable per existing policy);
- reserve=0 (with and without fuel) and reserve above current fuel are safe,
  while reserve equal to or above tank capacity is rejected;
- another tenant's or another site's reserve never affects this site's
  runway/headline/options.

Synthetic temp SQLite/loopback only; no real data, secrets, deployment,
provider calls or package installs.
"""
from datetime import datetime, timedelta, timezone
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

TOKEN = 'r' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'
EMAIL_A = 'synthetic-a99-a@example.invalid'
EMAIL_B = 'synthetic-a99-b@example.invalid'


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotReserveThresholdTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc)
        self.measured = (self.now - timedelta(hours=1)).isoformat()
        self.tenant_a = self.service.auth.create_tenant('Synthetic Operator A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic Operator B')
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

    def request(self, path, *, body=None, cookie=''):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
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

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def add_reading(self, cookie, site_id, *, fuel_level_l=185000,
                    reserve_l=50000, burn_lph=4200, capacity=500000, **extra):
        body = {
            'site_id': site_id,
            'measured_at': self.measured,
            'tank_capacity_l': capacity,
            'fuel_level_l': fuel_level_l,
            'burn_lph': burn_lph,
            'reserve_l': reserve_l,
        }
        body.update(extra)
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings', body=body, cookie=cookie)
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def runway(self, cookie, site_id, query=''):
        suffix = ('?' + query) if query else ''
        status, payload, headers, _raw = self.request(
            f'/api/pilot/sites/{site_id}/runway{suffix}', cookie=cookie)
        return status, payload, headers

    def assert_no_negative_hours(self, payload):
        for value in (payload['runway']['hours_to_reserve'],
                      payload['runway']['hours_to_empty']):
            self.assertIsNotNone(value)
            self.assertGreaterEqual(value, 0.0)
        for entry in payload['options']['items']:
            if entry['hours_to_reserve'] is not None:
                self.assertGreaterEqual(entry['hours_to_reserve'], 0.0, entry['id'])
            if entry['hours_gained'] is not None:
                self.assertGreaterEqual(entry['hours_gained'], 0.0, entry['id'])
        self.assertNotIn('"hours_to_reserve": -', json.dumps(payload))
        self.assertNotIn('"hours_gained": -', json.dumps(payload))

    def test_hours_to_reserve_zero_exactly_at_and_below_reserve_never_negative(self):
        reading_at = self.add_reading(
            self.cookie_a, 'site-at-reserve', fuel_level_l=50000, reserve_l=50000)
        self.assertEqual(reading_at['runway']['hours_to_reserve'], 0.0)
        self.assertTrue(reading_at['runway']['already_below_reserve'])
        status, at_payload, _ = self.runway(self.cookie_a, 'site-at-reserve')
        self.assertEqual(status, 200, at_payload)
        self.assertEqual(at_payload['runway']['hours_to_reserve'], 0.0)
        self.assertEqual(at_payload['runway']['hours_to_empty'], 11.9)
        self.assertTrue(at_payload['runway']['already_below_reserve'])
        self.assertEqual(at_payload['options']['baseline']['hours_to_reserve'], 0.0)
        self.assertTrue(at_payload['options']['baseline']['already_below_reserve'])
        self.assertTrue(at_payload['headline'].startswith(
            'Fuel is at or below reserve (0.0 hours of fuel left before reserve) '
            'from reading at '))
        self.assert_no_negative_hours(at_payload)

        reading_below = self.add_reading(
            self.cookie_a, 'site-below-reserve', fuel_level_l=49999,
            reserve_l=50000)
        self.assertEqual(reading_below['runway']['hours_to_reserve'], 0.0)
        status, below_payload, _ = self.runway(self.cookie_a, 'site-below-reserve')
        self.assertEqual(status, 200, below_payload)
        self.assertEqual(below_payload['runway']['hours_to_reserve'], 0.0)
        self.assertTrue(below_payload['runway']['already_below_reserve'])
        self.assertTrue(below_payload['headline'].startswith(
            'Fuel is at or below reserve (0.0 hours of fuel left before reserve)'))
        self.assertNotIn('already_below_reserve": false',
                         json.dumps(below_payload))
        self.assert_no_negative_hours(below_payload)

        # One litre above reserve is not marked already-below; positive small
        # headroom stays non-negative and rounds per existing policy.
        self.add_reading(self.cookie_a, 'site-above-reserve', fuel_level_l=50100,
                         reserve_l=50000)
        status, above_payload, _ = self.runway(self.cookie_a, 'site-above-reserve')
        self.assertEqual(status, 200, above_payload)
        self.assertFalse(above_payload['runway']['already_below_reserve'])
        self.assertGreaterEqual(above_payload['runway']['hours_to_reserve'], 0.0)
        self.assertEqual(above_payload['runway']['hours_to_reserve'], 0.02)
        self.assert_no_negative_hours(above_payload)

    def test_below_reserve_urgency_and_only_topup_can_restore_headroom(self):
        delivery = (self.now + timedelta(hours=9)).isoformat()
        self.add_reading(
            self.cookie_a, 'site-low-options', fuel_level_l=40000,
            reserve_l=50000, burn_lph=1000, capacity=100000,
            next_delivery_at=delivery, next_delivery_l=30000,
            delivery_confirmed=True)
        status, payload, _ = self.runway(
            self.cookie_a, 'site-low-options', 'topup_litres=20000')
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload['runway']['already_below_reserve'])
        self.assertEqual(payload['runway']['hours_to_reserve'], 0.0)
        self.assertTrue(payload['headline'].startswith(
            'Fuel is at or below reserve (0.0 hours of fuel left before reserve)'))
        self.assertTrue(payload['options']['baseline']['already_below_reserve'])

        do_nothing = option(payload, 'do_nothing')
        self.assertEqual(do_nothing['hours_to_reserve'], 0.0)
        self.assertEqual(do_nothing['hours_gained'], 0.0)
        self.assertIn('at or below reserve at measurement (0.0 h to reserve)',
                      do_nothing['summary'])
        bring = option(payload, 'bring_delivery_forward')
        self.assertTrue(bring['available'])
        self.assertFalse(bring['delivery_effect_applied'])
        self.assertEqual(bring['hours_to_reserve'], 0.0)
        self.assertEqual(bring['hours_gained'], 0.0)
        self.assertIn('already at/below reserve', bring['summary'])
        burn = option(payload, 'reduce_burn')
        self.assertTrue(burn['available'])
        self.assertEqual(burn['hours_to_reserve'], 0.0)
        self.assertEqual(burn['hours_gained'], 0.0)
        self.assertIn('already at/below reserve', burn['summary'])
        combined = option(payload, 'combined_delivery_and_burn_reduction')
        self.assertTrue(combined['available'])
        self.assertEqual(combined['hours_gained'], 0.0)
        self.assertIn('already at/below reserve', combined['summary'])

        topup = option(payload, 'emergency_topup')
        self.assertTrue(topup['available'])
        self.assertTrue(topup['fits_capacity'])
        self.assertEqual(topup['hours_to_reserve'], 10.0)
        self.assertEqual(topup['hours_gained'], 10.0)
        positive = [entry['id'] for entry in payload['options']['items']
                    if entry['available'] and (entry['hours_gained'] or 0) > 0]
        self.assertEqual(positive, ['emergency_topup'])
        self.assertIn('top up 20000 L: reserve breach 10.0 h (+10.0 h)', topup['summary'])
        self.assert_no_negative_hours(payload)

        # Default sizing computes litres needed for target 48 h from this reading:
        # 50000 + 1000*48 - 40000 = 58000 L (headroom 60000 L fits).
        status, default_payload, _ = self.runway(self.cookie_a, 'site-low-options')
        self.assertEqual(status, 200, default_payload)
        default_topup = option(default_payload, 'emergency_topup')
        self.assertEqual(default_topup['litres'], 58000.0)
        self.assertEqual(default_topup['litres_source'], 'computed_for_target')
        self.assertEqual(default_topup['hours_to_reserve'], 48.0)
        self.assertEqual(default_topup['hours_gained'], 48.0)
        self.assertEqual([entry['id'] for entry in default_payload['options']['items']
                          if entry['available'] and (entry['hours_gained'] or 0) > 0],
                         ['emergency_topup'])
        # Too small a top-up does not cross reserve; still no negative hours.
        status, small_payload, _ = self.runway(
            self.cookie_a, 'site-low-options', 'topup_litres=9000')
        self.assertEqual(status, 200, small_payload)
        small_topup = option(small_payload, 'emergency_topup')
        self.assertTrue(small_topup['available'])
        self.assertEqual(small_topup['hours_to_reserve'], 0.0)
        self.assertEqual(small_topup['hours_gained'], 0.0)
        self.assert_no_negative_hours(small_payload)

    def test_reserve_zero_above_fuel_and_invalid_reserve_boundaries(self):
        # reserve=0 with positive fuel: hours_to_reserve == hours_to_empty; no crash.
        self.add_reading(self.cookie_a, 'site-zero-reserve', fuel_level_l=185000,
                         reserve_l=0, burn_lph=4200)
        status, zero_payload, _ = self.runway(
            self.cookie_a, 'site-zero-reserve')
        self.assertEqual(status, 200, zero_payload)
        self.assertEqual(zero_payload['runway']['hours_to_reserve'], 44.05)
        self.assertEqual(zero_payload['runway']['hours_to_empty'], 44.05)
        self.assertFalse(zero_payload['runway']['already_below_reserve'])
        self.assertEqual(zero_payload['runway']['assumptions']['reserve_l'], 0.0)
        self.assertEqual(zero_payload['options']['baseline']['hours_to_reserve'], 44.05)
        self.assertTrue(zero_payload['headline'].startswith(
            f"{zero_payload['options']['baseline']['hours_to_reserve']:.1f} "
            'hours of fuel left before reserve'))
        self.assertEqual(option(zero_payload, 'emergency_topup')['litres'],
                         16600.0)
        self.assert_no_negative_hours(zero_payload)

        # reserve=0 with zero fuel: already at/below reserve, zero hours both.
        self.add_reading(self.cookie_a, 'site-zero-both', fuel_level_l=0,
                         reserve_l=0, burn_lph=4200)
        status, both_payload, _ = self.runway(self.cookie_a, 'site-zero-both')
        self.assertEqual(status, 200, both_payload)
        self.assertEqual(both_payload['runway']['hours_to_reserve'], 0.0)
        self.assertEqual(both_payload['runway']['hours_to_empty'], 0.0)
        self.assertTrue(both_payload['runway']['already_below_reserve'])
        self.assert_no_negative_hours(both_payload)

        # Reserve above current fuel (but below capacity) is accepted and flagged;
        # top-up sizing uses the site's own reserve threshold.
        self.add_reading(self.cookie_a, 'site-reserve-above-fuel',
                         fuel_level_l=40000, reserve_l=100000, burn_lph=1000,
                         capacity=500000)
        status, above_payload, _ = self.runway(
            self.cookie_a, 'site-reserve-above-fuel')
        self.assertEqual(status, 200, above_payload)
        self.assertEqual(above_payload['runway']['hours_to_reserve'], 0.0)
        self.assertEqual(above_payload['runway']['hours_to_empty'], 40.0)
        self.assertTrue(above_payload['runway']['already_below_reserve'])
        self.assertEqual(above_payload['runway']['assumptions']['reserve_l'], 100000.0)
        topup = option(above_payload, 'emergency_topup')
        self.assertEqual(topup['litres_needed_for_target'], 108000.0)
        self.assertEqual(topup['hours_to_reserve'], 48.0)
        self.assert_no_negative_hours(above_payload)

        # reserve equal to or above capacity is rejected atomically at HTTP.
        for site_id, reserve in (('site-reserve-eq-cap', 500000),
                                 ('site-reserve-gt-cap', 600000)):
            status, rejected, _headers, _raw = self.request('/api/pilot/readings', cookie=self.cookie_a, body={
                'site_id': site_id, 'measured_at': self.measured,
                'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                'burn_lph': 4200, 'reserve_l': reserve})
            self.assertEqual(status, 422, rejected)
            self.assertEqual(rejected['error'], 'Reading validation failed')
            self.assertIn('reserve_l must be less than tank_capacity_l',
                          rejected['errors'])
            status, missing, _ = self.runway(self.cookie_a, site_id)
            self.assertEqual(status, 404)
            self.assertEqual(missing['error'], 'No ingested readings for this site')

    def test_reserve_threshold_isolated_across_tenant_and_site(self):
        # Tenant A and tenant B share site id with different reserve thresholds.
        self.add_reading(self.cookie_a, 'site-shared', fuel_level_l=185000,
                         reserve_l=50000)
        self.add_reading(self.cookie_b, 'site-shared', fuel_level_l=185000,
                         reserve_l=150000)
        status, a_payload, _ = self.runway(self.cookie_a, 'site-shared')
        self.assertEqual(status, 200, a_payload)
        self.assertEqual(a_payload['tenant_id'], self.tenant_a)
        self.assertEqual(a_payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(a_payload['runway']['assumptions']['reserve_l'], 50000.0)
        self.assertEqual(option(a_payload, 'emergency_topup')['litres_needed_for_target'],
                         66600.0)
        status, b_payload, _ = self.runway(self.cookie_b, 'site-shared')
        self.assertEqual(status, 200, b_payload)
        self.assertEqual(b_payload['tenant_id'], self.tenant_b)
        self.assertEqual(b_payload['runway']['hours_to_reserve'], 8.33)
        self.assertEqual(b_payload['runway']['assumptions']['reserve_l'], 150000.0)
        self.assertEqual(option(b_payload, 'emergency_topup')['litres_needed_for_target'],
                         166600.0)
        self.assertNotIn('"reserve_l": 150000.0', json.dumps(a_payload))
        self.assertNotIn(self.tenant_b, json.dumps(a_payload))
        self.assertNotIn('"reserve_l": 50000.0', json.dumps(b_payload))
        self.assertNotIn(self.tenant_a, json.dumps(b_payload))

        # Same tenant: site-b reserve 150000 and site-c reserve 0 do not alter site-a.
        self.add_reading(self.cookie_a, 'site-b', fuel_level_l=185000,
                         reserve_l=150000)
        self.add_reading(self.cookie_a, 'site-c', fuel_level_l=185000,
                         reserve_l=0)
        status, site_a_again, _ = self.runway(self.cookie_a, 'site-shared')
        self.assertEqual(status, 200, site_a_again)
        self.assertEqual({k: v for k, v in site_a_again.items() if k != 'as_of'},
                         {k: v for k, v in a_payload.items() if k != 'as_of'})
        status, site_b, _ = self.runway(self.cookie_a, 'site-b')
        self.assertEqual(status, 200, site_b)
        self.assertEqual(site_b['runway']['hours_to_reserve'], 8.33)
        self.assertEqual(site_b['runway']['assumptions']['reserve_l'], 150000.0)
        status, site_c, _ = self.runway(self.cookie_a, 'site-c')
        self.assertEqual(status, 200, site_c)
        self.assertEqual(site_c['runway']['hours_to_reserve'], 44.05)
        self.assertEqual(site_c['runway']['assumptions']['reserve_l'], 0.0)
        self.assertNotIn('"reserve_l": 150000.0', json.dumps(site_c))
        self.assertNotIn('"reserve_l": 50000.0', json.dumps(site_b))


if __name__ == '__main__':
    unittest.main()
