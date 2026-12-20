"""A96 focused proof: burn/consumption schedule runway boundaries.

Audit summary (covered elsewhere, not duplicated here):
- Pilot readings store one constant ``burn_lph`` per reading and reject zero,
  negative, non-finite or non-positive-ingestion values; pure pilot runway and
  options return explicit unknown for zero/negative/missing burn.
- The continuity planner accepts piecewise ``burn_schedule`` entries and already
  rejects negative hours and duplicate change times; its typed API contract
  rejects bool/unknown/bad shapes.

This file covers the remaining uncovered boundaries only:
(a) a higher pilot burn shortens baseline runway and burn-reduction options
    with exact arithmetic on the live HTTP runway route;
(b) a variable ``burn_schedule`` rejects negative rates and handles a mid-window
    zero-burn segment safely (stops consumption, null depletion if unreached);
(c) multiple out-of-order schedule entries apply chronologically, including
    raising, zeroing and lowering the rate mid-window;
(d) another tenant's or another site's different (and newer) burn reading never
    changes this site's runway, baseline or options.

Synthetic temp SQLite/loopback only; no production changes, secrets, deployment,
provider calls, package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining import calculate_continuity
from corridor_lifeline.mining_server import MiningService

TOKEN = 'u' * 32
PASSWORD_A = 'correct-horse-A96-a'
PASSWORD_B = 'correct-horse-A96-b'
EMAIL_A = 'synthetic-a96-a@example.invalid'
EMAIL_B = 'synthetic-a96-b@example.invalid'


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class BurnScheduleContinuityTests(unittest.TestCase):
    """Pure deterministic continuity planner checks for variable schedules."""

    def setUp(self):
        self.base = {
            'fuel_l': 100,
            'consumption_lph': 2,
            'reserve_l': 90,
            'delivery_hours': 10,
            'delivery_l': 0,
            'horizon_hours': 10,
            'downtime_cost_audph': 1,
        }

    def test_variable_schedule_rejects_negative_rate_and_handles_mid_window_zero(self):
        for negative in (-0.01, -1, -4200):
            with self.subTest(negative=negative):
                with self.assertRaises(ValueError):
                    calculate_continuity(dict(
                        self.base,
                        burn_schedule=[{'hours': 2, 'consumption_lph': negative}]))

        # Zero burn mid-window is accepted per policy: consumption stops for
        # that segment, no interruption is invented, and unreached thresholds
        # stay null instead of being silently computed as infinite.
        inputs = dict(
            self.base, fuel_l=10, reserve_l=0, delivery_hours=6,
            horizon_hours=6,
            burn_schedule=[{'hours': 2, 'consumption_lph': 0},
                           {'hours': 5, 'consumption_lph': 1}])
        result = calculate_continuity(inputs)
        # 0-2 h: 2 L/h burns 4 L (10 -> 6); 2-5 h: zero burn keeps 6 L;
        # 5-6 h: 1 L/h burns 1 L (6 -> 5).
        self.assertEqual(result['fuel_at_horizon_l'], 5.0)
        self.assertIsNone(result['hours_to_reserve'])
        self.assertIsNone(result['hours_to_physical_depletion'])
        self.assertEqual(result['interruption_hours'], 0.0)
        self.assertEqual(result['exposure_aud'], 0.0)
        rates_by_boundary = {}
        for row in result['inventory_trace']:
            rates_by_boundary[row['hours']] = row['consumption_lph']
        self.assertEqual(rates_by_boundary, {0.0: 2.0, 2.0: 0.0,
                                             5.0: 1.0, 6.0: 1.0})
        json.dumps(result, allow_nan=False)

    def test_multiple_out_of_order_schedule_entries_apply_chronologically(self):
        schedule = [
            {'hours': 7, 'consumption_lph': 1},
            {'hours': 3, 'consumption_lph': 5},
            {'hours': 5, 'consumption_lph': 0},
        ]
        result = calculate_continuity(dict(self.base, burn_schedule=schedule))
        # 0-3 h at 2 L/h: 100 -> 94; 3-5 h at 5 L/h: 94 -> 84;
        # 5-7 h at 0 L/h: 84 -> 84; 7-10 h at 1 L/h: 84 -> 81.
        self.assertEqual(result['fuel_at_horizon_l'], 81.0)
        self.assertAlmostEqual(result['hours_to_reserve'], 3.8)
        self.assertIsNone(result['hours_to_physical_depletion'])
        self.assertEqual(result['interruption_hours'], 0.0)
        rates_by_boundary = {}
        for row in result['inventory_trace']:
            rates_by_boundary[row['hours']] = row['consumption_lph']
        self.assertEqual(rates_by_boundary, {0.0: 2.0, 3.0: 5.0, 5.0: 0.0,
                                             7.0: 1.0, 10.0: 1.0})
        # Input list ordering does not change the chronological result.
        reversed_result = calculate_continuity(dict(
            self.base, burn_schedule=list(reversed(schedule))))
        self.assertEqual(reversed_result, result)

        # Same change times/rates but swapped positions produce different,
        # time-accurate outcomes: the early-high case hits reserve sooner and
        # burns more by the horizon than the late-high case.
        early_high = calculate_continuity(dict(
            self.base,
            burn_schedule=[{'hours': 3, 'consumption_lph': 5},
                           {'hours': 7, 'consumption_lph': 1}]))
        late_high = calculate_continuity(dict(
            self.base,
            burn_schedule=[{'hours': 3, 'consumption_lph': 1},
                           {'hours': 7, 'consumption_lph': 5}]))
        self.assertEqual(early_high['fuel_at_horizon_l'], 71.0)
        self.assertEqual(late_high['fuel_at_horizon_l'], 75.0)
        self.assertAlmostEqual(early_high['hours_to_reserve'], 3.8)
        self.assertAlmostEqual(late_high['hours_to_reserve'], 7.0)


class PilotBurnRunwayHTTPTests(unittest.TestCase):
    """Live loopback pilot runway/options route over synthetic temp SQLite."""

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
        raw_body = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw_body), resp.headers
        return resp.status, raw_body, resp.headers

    def login(self, email, password):
        status, payload, headers = self.request(
            '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def reading_body(self, site_id='site-a', **overrides):
        body = {
            'site_id': site_id,
            'measured_at': self.measured,
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        body.update(overrides)
        return body

    def add_reading(self, cookie, body):
        status, payload, _headers = self.request(
            '/api/pilot/readings', body=body, cookie=cookie)
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def runway(self, cookie, site_id):
        return self.request(f'/api/pilot/sites/{site_id}/runway', cookie=cookie)

    def test_higher_burn_shortens_runway_and_options_with_exact_arithmetic(self):
        cases = [
            (1000, 135.0, 185.0, 800.0, 168.75),
            (2000, 67.5, 92.5, 1600.0, 84.38),
            (4200, 32.14, 44.05, 3360.0, 40.18),
            (8400, 16.07, 22.02, 6720.0, 20.09),
        ]
        reserve_hours = []
        for burn, expected_reserve, expected_empty, reduced_burn, reduced_hours in cases:
            with self.subTest(burn=burn):
                site_id = f'synthetic-burn-{burn}'
                reading = self.add_reading(
                    self.cookie_a,
                    self.reading_body(site_id, burn_lph=burn))
                status, payload, headers = self.runway(self.cookie_a, site_id)
                self.assertEqual(status, 200, payload)
                self.assertIsNone(headers.get('Set-Cookie'))
                self.assertEqual(payload['site_id'], site_id)
                self.assertEqual(payload['reading_id'], reading['id'])
                self.assertEqual(payload['runway']['hours_to_reserve'],
                                 expected_reserve)
                self.assertEqual(payload['runway']['hours_to_empty'],
                                 expected_empty)
                self.assertEqual(payload['runway']['assumptions']['burn_lph'],
                                 float(burn))
                self.assertEqual(payload['options']['baseline']['hours_to_reserve'],
                                 expected_reserve)
                self.assertEqual(payload['headline'].split(' ', 1)[0],
                                 f'{expected_reserve:.1f}')
                self.assertEqual(option(payload, 'do_nothing')['hours_to_reserve'],
                                 expected_reserve)
                reduce_burn = option(payload, 'reduce_burn')
                self.assertTrue(reduce_burn['available'])
                self.assertEqual(reduce_burn['burn_reduction_pct'], 20.0)
                self.assertEqual(reduce_burn['modelled_burn_lph'], reduced_burn)
                self.assertEqual(reduce_burn['hours_to_reserve'], reduced_hours)
                reserve_hours.append(payload['runway']['hours_to_reserve'])

        self.assertEqual(reserve_hours, sorted(reserve_hours, reverse=True))
        self.assertGreater(reserve_hours[0], reserve_hours[-1])

    def test_other_tenant_and_site_burn_never_affects_this_site(self):
        # Tenant B owns the same site name with a much lower burn; tenant A has
        # its own higher-burn reading for that same site id.
        b_shared = self.add_reading(
            self.cookie_b, self.reading_body('site-shared', burn_lph=2000))
        a_shared = self.add_reading(
            self.cookie_a, self.reading_body('site-shared', burn_lph=4200))

        status, a_payload, _ = self.runway(self.cookie_a, 'site-shared')
        self.assertEqual(status, 200, a_payload)
        self.assertEqual(a_payload['tenant_id'], self.tenant_a)
        self.assertEqual(a_payload['reading_id'], a_shared['id'])
        self.assertEqual(a_payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(a_payload['runway']['assumptions']['burn_lph'], 4200.0)
        self.assertEqual(a_payload['options']['baseline']['hours_to_reserve'], 32.14)
        self.assertEqual(option(a_payload, 'reduce_burn')['modelled_burn_lph'],
                         3360.0)
        self.assertEqual(option(a_payload, 'reduce_burn')['hours_to_reserve'], 40.18)

        status, b_payload, _ = self.runway(self.cookie_b, 'site-shared')
        self.assertEqual(status, 200, b_payload)
        self.assertEqual(b_payload['tenant_id'], self.tenant_b)
        self.assertEqual(b_payload['reading_id'], b_shared['id'])
        self.assertEqual(b_payload['runway']['hours_to_reserve'], 67.5)
        self.assertEqual(b_payload['runway']['assumptions']['burn_lph'], 2000.0)
        self.assertEqual(b_payload['options']['baseline']['hours_to_reserve'], 67.5)
        self.assertEqual(option(b_payload, 'reduce_burn')['modelled_burn_lph'],
                         1600.0)
        self.assertEqual(option(b_payload, 'reduce_burn')['hours_to_reserve'], 84.38)
        self.assertNotEqual(a_payload['headline'], b_payload['headline'])

        # Same tenant: another site with a lower burn and a NEWER reading must
        # still not become latest for site-shared or alter its options.
        newer = (self.now - timedelta(minutes=30)).isoformat()
        other = self.add_reading(
            self.cookie_a,
            self.reading_body('site-b', burn_lph=1000, measured_at=newer))

        status, a_again, _ = self.runway(self.cookie_a, 'site-shared')
        self.assertEqual(status, 200, a_again)
        self.assertEqual(
            {k: v for k, v in a_again.items() if k != 'as_of'},
            {k: v for k, v in a_payload.items() if k != 'as_of'})
        status, b_again, _ = self.runway(self.cookie_b, 'site-shared')
        self.assertEqual(status, 200, b_again)
        self.assertEqual(
            {k: v for k, v in b_again.items() if k != 'as_of'},
            {k: v for k, v in b_payload.items() if k != 'as_of'})

        status, other_payload, _ = self.runway(self.cookie_a, 'site-b')
        self.assertEqual(status, 200, other_payload)
        self.assertEqual(other_payload['tenant_id'], self.tenant_a)
        self.assertEqual(other_payload['reading_id'], other['id'])
        self.assertEqual(other_payload['runway']['hours_to_reserve'], 135.0)
        self.assertEqual(other_payload['runway']['assumptions']['burn_lph'], 1000.0)
        self.assertEqual(other_payload['options']['baseline']['hours_to_reserve'],
                         135.0)
        self.assertEqual(option(other_payload, 'reduce_burn')['modelled_burn_lph'],
                         800.0)


if __name__ == '__main__':
    unittest.main()
