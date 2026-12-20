"""A111 focused proof: pilot options extreme-value internal invariants post-A100.

A100 made derived top-up target sizing finite-safe at extreme burn. This file
covers the remaining uncovered extreme-parameter invariant:
- valid near-minimum burn (finite baseline runway) combined with large
  burn-reduction percentage overflows reduced-burn runway; the option must be
  honestly labelled out_of_range with null hours/gain/breach and valid finite
  JSON (previously produced inf / HTTP 400 Invalid request);
- huge tank/level/burn/target combinations keep every numeric output finite,
  response size bounded, and unavailable options honestly labelled;
- the same valid near-min burn + high reduction over the live HTTP runway
  route returns 200 finite bounded JSON.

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

from corridor_lifeline import fuel_ingestion, pilot_options
from corridor_lifeline.mining_server import MiningService

TOKEN = 'x' * 32
PASSWORD = 'correct-horse-A1'
EMAIL = 'synthetic-a111@example.invalid'
MEASURED = '2026-12-20T06:00:00+08:00'
MAX_FLOAT = 1.7976931348623157e308


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotOptionsExtremeInvariantTests(unittest.TestCase):
    def assert_finite_bounded_result(self, result, label):
        text = json.dumps(result, allow_nan=False, ensure_ascii=False)
        self.assertLess(len(text), 50000, f'{label}: response unexpectedly huge')
        self.assertNotIn('Infinity', text, label)
        self.assertNotIn('NaN', text, label)
        self.assertNotIn('inf L', text, label)
        self.assertIn('Options: ', result['headline'], label)
        self.assertTrue(result['options']['items'], label)
        for entry in result['options']['items']:
            self.assertEqual(entry['cost_feasibility'],
                             pilot_options.COST_FEASIBILITY_NOTE)
            if entry['available']:
                self.assertEqual(entry['status'], 'modelled', (label, entry['id']))
                self.assertIsNotNone(entry['hours_to_reserve'], (label, entry['id']))
                self.assertTrue(math.isfinite(entry['hours_to_reserve']),
                                (label, entry['id']))
                self.assertTrue(math.isfinite(entry['hours_gained']),
                                (label, entry['id']))
                self.assertGreaterEqual(entry['hours_to_reserve'], 0.0)
                self.assertGreaterEqual(entry['hours_gained'], 0.0)
            else:
                self.assertIn(entry['status'],
                              ('out_of_range', 'capacity_exceeded',
                               'unavailable_missing_delivery'), (label, entry['id']))
                self.assertIsNone(entry['hours_to_reserve'], (label, entry['id']))
                self.assertIsNone(entry['hours_gained'], (label, entry['id']))
                self.assertIsNone(entry['new_reserve_breach_at'], (label, entry['id']))
                self.assertNotIn('inf', entry['summary'].lower(), (label, entry['id']))
                self.assertNotIn('nan', entry['summary'].lower(), (label, entry['id']))
        # Recursively check every number in the payload is finite.
        def walk(value, path):
            if isinstance(value, bool) or value is None or isinstance(value, str):
                return
            if isinstance(value, (int, float)):
                self.assertTrue(math.isfinite(value), f'{label} {path}={value!r}')
                return
            if isinstance(value, list):
                for index, item in enumerate(value):
                    walk(item, f'{path}[{index}]')
            elif isinstance(value, dict):
                for key, item in value.items():
                    walk(item, f'{path}.{key}')
            else:
                self.fail(f'{label} unexpected type {type(value)} at {path}')
        walk(result, 'result')

    def test_near_min_burn_high_reduction_overflow_is_explicit_out_of_range(self):
        # Near-minimum accepted burn: baseline 135000 / 1.1e-303 = 1.227e308 h
        # is finite, but 50%/90% reduction overflows float range.
        reading_dict = {
            'site_id': 'site-near-min-reduction',
            'measured_at': MEASURED,
            'tank_capacity_l': 500000.0,
            'fuel_level_l': 185000.0,
            'burn_lph': 1.1e-303,
            'reserve_l': 50000.0,
        }
        reading, errors = fuel_ingestion.validate_reading(
            {k: str(v) for k, v in reading_dict.items()})
        self.assertEqual(errors, [])
        self.assertTrue(math.isfinite(reading['runway']['hours_to_reserve']))
        for pct in (50.0, 90.0):
            with self.subTest(pct=pct):
                result = pilot_options.build_runway_options(
                    reading, parameters={'burn_reduction_pct': pct})
                self.assert_finite_bounded_result(result, f'near-min pct={pct}')
                reduce_burn = option(result, 'reduce_burn')
                self.assertFalse(reduce_burn['available'])
                self.assertEqual(reduce_burn['status'], 'out_of_range')
                self.assertEqual(reduce_burn['burn_reduction_pct'], pct)
                self.assertTrue(math.isfinite(reduce_burn['modelled_burn_lph']))
                self.assertIn('out of range', reduce_burn['summary'])
                self.assertNotIn('features', reduce_burn['summary'])
                # Default 20% reduction is finite for this accepted burn.
                default = pilot_options.build_runway_options(reading)
                self.assert_finite_bounded_result(default, 'near-min default')
                self.assertTrue(option(default, 'reduce_burn')['available'])

    def test_extreme_tank_burn_target_combinations_finite_and_bounded(self):
        cases = [
            # Near-min burn with confirmed delivery and max target/pct/reduction.
            ('near-min-delivery', {
                'tank_capacity_l': 500000.0, 'fuel_level_l': 185000.0,
                'reserve_l': 50000.0, 'burn_lph': 2e-303,
                'next_delivery_at': '2026-12-20T16:00:00+08:00',
                'next_delivery_l': 120000.0, 'delivery_confirmed': True,
            }, {
                'burn_reduction_pct': 90.0, 'target_runway_hours': 8760.0,
                'delivery_advance_hours': 720.0, 'safety_buffer_hours': 168.0,
            }),
            # Huge tank/level at max float with modest burn.
            ('huge-tank-level', {
                'tank_capacity_l': MAX_FLOAT, 'fuel_level_l': MAX_FLOAT,
                'reserve_l': 0.0, 'burn_lph': 4200.0,
            }, None),
            # Huge burn with max tank/level, max target and supplied max top-up.
            ('huge-burn-tank', {
                'tank_capacity_l': MAX_FLOAT, 'fuel_level_l': MAX_FLOAT,
                'reserve_l': 0.0, 'burn_lph': 1e308,
                'next_delivery_at': '2026-12-20T16:00:00+08:00',
                'next_delivery_l': MAX_FLOAT, 'delivery_confirmed': True,
            }, {
                'burn_reduction_pct': 90.0, 'target_runway_hours': 8760.0,
                'topup_litres': 10000000.0, 'topup_litres_supplied': True,
                'delivery_advance_hours': 0.0, 'safety_buffer_hours': 0.0,
            }),
            # Huge burn/tank + max top-up supplied + default target overflow.
            ('huge-burn-default-target', {
                'tank_capacity_l': MAX_FLOAT, 'fuel_level_l': MAX_FLOAT,
                'reserve_l': 0.0, 'burn_lph': 1e308,
            }, {
                'burn_reduction_pct': 1.0, 'target_runway_hours': 8760.0,
                'topup_litres_supplied': False,
            }),
            # Huge burn with headroom so supplied max top-up stays finite/modelled.
            ('huge-burn-supplied-modelled', {
                'tank_capacity_l': MAX_FLOAT, 'fuel_level_l': 1000.0,
                'reserve_l': 0.0, 'burn_lph': 1e308,
            }, {
                'burn_reduction_pct': 90.0, 'target_runway_hours': 8760.0,
                'topup_litres': 10000000.0, 'topup_litres_supplied': True,
            }),
            # Very large tank with tiny-but-finite burn/runway.
            ('huge-tank-tiny-burn', {
                'tank_capacity_l': 1e300, 'fuel_level_l': 1e300,
                'reserve_l': 1e299, 'burn_lph': 1e20,
            }, {
                'burn_reduction_pct': 90.0, 'target_runway_hours': 8760.0,
                'topup_litres': 10000000.0, 'topup_litres_supplied': True,
            }),
        ]
        for label, overrides, parameters in cases:
            with self.subTest(case=label):
                row = {
                    'site_id': 'site-' + label,
                    'measured_at': MEASURED,
                    'tank_capacity_l': 500000.0,
                    'fuel_level_l': 185000.0,
                    'burn_lph': 4200.0,
                    'reserve_l': 50000.0,
                }
                row.update(overrides)
                data = {k: repr(v) if isinstance(v, float) else v
                        for k, v in row.items()}
                reading, errors = fuel_ingestion.validate_reading(data)
                self.assertEqual(errors, [], label)
                result = pilot_options.build_runway_options(
                    reading, parameters=parameters)
                self.assert_finite_bounded_result(result, label)
                # Extremely large derived target litres stays non-finite-safe.
                topup = option(result, 'emergency_topup')
                if label in ('huge-burn-supplied-modelled', 'near-min-delivery',
                             'huge-tank-level'):
                    self.assertTrue(topup['available'], label)
                    self.assertEqual(topup['status'], 'modelled', label)
                    self.assertTrue(math.isfinite(topup['hours_to_reserve']), label)
                elif label in ('huge-burn-default-target',):
                    self.assertFalse(topup['available'], label)
                    self.assertEqual(topup['status'], 'out_of_range', label)
                    self.assertNotIn('litres', topup, label)
                else:
                    # Headroom is zero on these max-level cases: supplied or
                    # derived top-ups are honestly capacity_exceeded, never inf.
                    self.assertFalse(topup['available'], label)
                    self.assertIn(topup['status'],
                                  ('capacity_exceeded', 'out_of_range'), label)

    def test_http_near_min_burn_high_reduction_returns_finite_200(self):
        tmp = tempfile.TemporaryDirectory()
        service = MiningService(tmp.name, TOKEN, auth_iterations=1000)
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        cookie = ''

        def request(path, body=None):
            nonlocal cookie
            headers = {'Origin': base, 'X-AtlasIQ-Token': service.csrf}
            if cookie:
                headers['Cookie'] = cookie
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                headers['Content-Type'] = 'application/json'
            req = Request(base + path, data=data, headers=headers,
                          method='POST' if data is not None else 'GET')
            try:
                resp = urlopen(req, timeout=5)
            except HTTPError as exc:
                resp = exc
            raw = resp.read()
            if 'json' in (resp.headers.get('Content-Type') or ''):
                return resp.status, json.loads(raw), resp.headers, raw
            return resp.status, raw, resp.headers, raw

        try:
            tenant = service.auth.create_tenant('Synthetic A111 Operator')
            service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
            status, payload, headers, _ = request(
                '/api/pilot/login', {'email': EMAIL, 'password': PASSWORD})
            self.assertEqual(status, 200, payload)
            cookie = headers['Set-Cookie'].split(';', 1)[0]
            measured = (
                datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            body = {
                'site_id': 'site-http-near-min',
                'measured_at': measured,
                'tank_capacity_l': 500000,
                'fuel_level_l': 185000,
                'burn_lph': 1.1e-303,
                'reserve_l': 50000,
            }
            status, created, _headers, _raw = request('/api/pilot/readings', body)
            self.assertEqual(status, 201, created)
            status, payload, headers, raw = request(
                '/api/pilot/sites/site-http-near-min/runway'
                '?burn_reduction_pct=90&target_runway_hours=8760'
                '&topup_litres=10000000')
            self.assertEqual(status, 200, payload)
            self.assertIsNone(headers.get('Set-Cookie'))
            self.assert_finite_bounded_result(payload, 'http near-min pct=90')
            reduce_burn = option(payload, 'reduce_burn')
            self.assertFalse(reduce_burn['available'])
            self.assertEqual(reduce_burn['status'], 'out_of_range')
            self.assertEqual(reduce_burn['hours_to_reserve'], None)
            self.assertEqual(reduce_burn['hours_gained'], None)
            self.assertIn('out of range', reduce_burn['summary'])
            self.assertNotIn(b'Infinity', raw)
            self.assertNotIn(b'NaN', raw)
            self.assertLess(len(raw), 50000)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            service.close()
            tmp.cleanup()


if __name__ == '__main__':
    unittest.main()
