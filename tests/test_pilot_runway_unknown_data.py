"""A128 focused proof: pilot runway unknown/stale/partial-data degradation.

Existing coverage already proves pure invalid/missing/zero burn -> unknown
runway/options (tests/test_ingestion_runway_integrity.py:54-90;
tests/test_pilot_options.py:325-343), no-capacity options unknown
(test_pilot_options.py:339-341), missing/future/stale/corrupt stored site
handling (tests/test_ingestion_runway_integrity.py:514-557;
tests/test_pilot_runway_freshness.py:231-295), and extreme/unknown monotonic
edges (tests/test_pilot_runway_monotonicity.py:157-172). This file covers the
remaining unasserted degradation gaps:
- partial/nonfinite legacy payload fields (missing burn/tank/delivery or raw
  NaN/Infinity stored in payload) never invent numeric runway/options and
  serialize to strict finite JSON (no NaN/Infinity constants/leaks);
- missing tank keeps the capacity-independent baseline runway known while
  capacity-dependent options/headline explicitly flag tank_capacity_l required;
- unknown + stale readings expose stale flag consistently with no numbers;
- live HTTP corrupt stored rows return 200 finite-JSON unknown degradation
  instead of failing JSON serialization.

Synthetic temp SQLite/loopback and pure fixtures only; no real data, secrets,
deployment, provider calls or package installs.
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

TOKEN = 'n' * 32
PASSWORD = 'correct-horse-A1'
EMAIL = 'synthetic-a128@example.invalid'
MEASURED = '2026-12-20T06:00:00+08:00'
OLD_MEASURED = '2020-01-01T00:00:00+00:00'


def synthetic_reading(**overrides):
    reading = {
        'site_id': 'synthetic-unknown-site',
        'measured_at': MEASURED,
        'tank_capacity_l': 500000.0,
        'fuel_level_l': 185000.0,
        'burn_lph': 4200.0,
        'reserve_l': 50000.0,
    }
    reading.update(overrides)
    return reading


def assert_all_numbers_finite(test, value, path='root'):
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, (int, float)):
        test.assertTrue(math.isfinite(value), f'{path}={value!r} not finite')
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            assert_all_numbers_finite(test, item, f'{path}[{index}]')
        return
    if isinstance(value, dict):
        for key, item in value.items():
            assert_all_numbers_finite(test, item, f'{path}.{key}')
        return
    test.fail(f'unexpected JSON type at {path}: {type(value)!r}')


class PilotRunwayUnknownDataPureTests(unittest.TestCase):
    def assert_unknown_options(self, result, label):
        self.assertTrue(result['options']['unknown'], label)
        self.assertEqual(result['options']['items'], [], label)
        self.assertNotIn('baseline', result['options'], label)
        self.assertTrue(result['options'].get('reason'), label)
        self.assertTrue(result['headline'].startswith(
            'Fuel runway unavailable from reading at '), label)
        self.assertIn('Options: none can be computed', result['headline'], label)
        json.dumps(result, allow_nan=False, ensure_ascii=False)
        assert_all_numbers_finite(self, result, label)

    def test_missing_or_nonfinite_burn_level_reserve_never_invent_values(self):
        cases = [
            ('missing_burn', {'burn_lph': None}),
            ('missing_burn_key', {'burn_lph': '__DELETE__'}),
            ('zero_burn', {'burn_lph': 0.0}),
            ('negative_burn', {'burn_lph': -4200.0}),
            ('nan_burn', {'burn_lph': float('nan')}),
            ('inf_burn', {'burn_lph': float('inf')}),
            ('nan_level', {'fuel_level_l': float('nan')}),
            ('inf_level', {'fuel_level_l': float('inf')}),
            ('missing_level', {'fuel_level_l': None}),
            ('nan_reserve', {'reserve_l': float('nan')}),
            ('neg_inf_reserve', {'reserve_l': float('-inf')}),
            ('missing_reserve', {'reserve_l': None}),
            ('nonnumeric_burn', {'burn_lph': 'unknown'}),
        ]
        for label, overrides in cases:
            with self.subTest(case=label):
                reading = synthetic_reading()
                for key, value in overrides.items():
                    if value == '__DELETE__':
                        reading.pop(key, None)
                    else:
                        reading[key] = value
                runway = fuel_ingestion.runway(reading)
                self.assertTrue(runway.get('unknown'), runway)
                self.assertIsNone(runway['hours_to_reserve'])
                self.assertIsNone(runway['hours_to_empty'])
                self.assertIsNone(runway['already_below_reserve'])
                for field in ('fuel_level_l', 'burn_lph', 'reserve_l'):
                    value = runway['assumptions'][field]
                    self.assertTrue(value is None or math.isfinite(value),
                                    (label, field, value))
                json.dumps(runway, allow_nan=False)
                assert_all_numbers_finite(self, runway, f'{label}.runway')
                result = pilot_options.build_runway_options(reading)
                self.assert_unknown_options(result, f'{label}.options')

    def test_missing_tank_keeps_baseline_known_but_options_flag_capacity_needed(self):
        for label, overrides in (
                ('missing_tank_key', {'tank_capacity_l': '__DELETE__'}),
                ('tank_none', {'tank_capacity_l': None}),
                ('tank_nan', {'tank_capacity_l': float('nan')}),
                ('tank_inf', {'tank_capacity_l': float('inf')})):
            with self.subTest(case=label):
                reading = synthetic_reading()
                for key, value in overrides.items():
                    if value == '__DELETE__':
                        reading.pop(key, None)
                    else:
                        reading[key] = value
                runway = fuel_ingestion.runway(reading)
                # Baseline hours do not depend on tank capacity; no invented
                # delivery/options values are produced.
                self.assertFalse(runway.get('unknown'), runway)
                self.assertEqual(runway['hours_to_reserve'], 32.14)
                self.assertEqual(runway['hours_to_empty'], 44.05)
                json.dumps(runway, allow_nan=False)
                assert_all_numbers_finite(self, runway, f'{label}.runway')
                result = pilot_options.build_runway_options(reading)
                self.assertTrue(result['options']['unknown'])
                self.assertEqual(result['options']['items'], [])
                self.assertIn('tank_capacity_l', result['options']['reason'])
                self.assertIn('tank_capacity_l', result['headline'])
                self.assertIn('Options: none can be computed', result['headline'])
                json.dumps(result, allow_nan=False)
                assert_all_numbers_finite(self, result, f'{label}.options')

        # Confirmed delivery additionally needs tank capacity -> whole runway unknown.
        for missing_tank in (True, False):
            reading = synthetic_reading(
                next_delivery_at='2026-12-20T16:00:00+08:00',
                next_delivery_l=120000.0, delivery_confirmed=True)
            if missing_tank:
                reading.pop('tank_capacity_l', None)
            reading['tank_capacity_l'] = None if missing_tank else float('nan')
            runway = fuel_ingestion.runway(reading)
            self.assertTrue(runway.get('unknown'), runway)
            self.assertIn('tank_capacity_l', runway['reason'])
            self.assertIsNone(runway['hours_to_reserve'])
            json.dumps(runway, allow_nan=False)
            result = pilot_options.build_runway_options(reading)
            self.assert_unknown_options(result, f'confirmed-delivery-missing-tank-{missing_tank}')

    def test_partial_or_nonfinite_delivery_fields_never_invent_delivery_or_values(self):
        cases = [
            # Confirmed delivery with missing/invalid timestamp or quantity.
            ('confirmed_missing_quantity', {
                'next_delivery_at': '2026-12-20T16:00:00+08:00',
                'delivery_confirmed': True}),
            ('confirmed_missing_timestamp', {
                'next_delivery_l': 120000.0, 'delivery_confirmed': True}),
            ('confirmed_nan_quantity', {
                'next_delivery_at': '2026-12-20T16:00:00+08:00',
                'next_delivery_l': float('nan'), 'delivery_confirmed': True}),
            ('confirmed_inf_quantity', {
                'next_delivery_at': '2026-12-20T16:00:00+08:00',
                'next_delivery_l': float('inf'), 'delivery_confirmed': True}),
            ('confirmed_invalid_timestamp', {
                'next_delivery_at': 'not-a-timestamp',
                'next_delivery_l': 120000.0, 'delivery_confirmed': True}),
            ('confirmed_before_measured', {
                'next_delivery_at': '2026-12-19T16:00:00+08:00',
                'next_delivery_l': 120000.0, 'delivery_confirmed': True}),
        ]
        for label, overrides in cases:
            with self.subTest(case=label):
                reading = synthetic_reading(**overrides)
                runway = fuel_ingestion.runway(reading)
                self.assertTrue(runway.get('unknown'), runway)
                self.assertIsNone(runway['hours_to_reserve'])
                self.assertIsNone(runway['hours_to_empty'])
                self.assertFalse(runway['assumptions']['confirmed_delivery_counted'])
                json.dumps(runway, allow_nan=False)
                assert_all_numbers_finite(self, runway, f'{label}.runway')
                result = pilot_options.build_runway_options(reading)
                self.assert_unknown_options(result, f'{label}.options')

        # Unconfirmed or absent delivery is never counted; baseline remains known.
        for label, overrides in (
                ('no_delivery_fields', {}),
                ('unconfirmed_partial_delivery', {
                    'next_delivery_at': '2026-12-20T16:00:00+08:00',
                    'delivery_confirmed': False}),
                ('unconfirmed_nan_quantity', {
                    'next_delivery_at': '2026-12-20T16:00:00+08:00',
                    'next_delivery_l': float('nan'), 'delivery_confirmed': False})):
            with self.subTest(unconfirmed=label):
                reading = synthetic_reading(**overrides)
                runway = fuel_ingestion.runway(reading)
                self.assertFalse(runway.get('unknown'), runway)
                self.assertEqual(runway['hours_to_reserve'], 32.14)
                self.assertNotIn('hours_to_reserve_with_confirmed_delivery', runway)
                self.assertFalse(runway['assumptions']['confirmed_delivery_counted'])
                json.dumps(runway, allow_nan=False)
                result = pilot_options.build_runway_options(reading)
                self.assertFalse(result['options']['unknown'])
                bring = next(item for item in result['options']['items']
                             if item['id'] == 'bring_delivery_forward')
                self.assertFalse(bring['available'])
                self.assertIn('not modelled', bring['summary'])
                json.dumps(result, allow_nan=False)
                assert_all_numbers_finite(self, result, f'{label}.options')

    def test_stale_combined_with_unknown_keeps_flags_and_no_invented_numbers(self):
        reading = synthetic_reading(measured_at=OLD_MEASURED)
        reading.pop('burn_lph', None)
        runway = fuel_ingestion.runway(reading)
        self.assertTrue(runway.get('unknown'))
        self.assertIsNone(runway['hours_to_reserve'])
        json.dumps(runway, allow_nan=False)
        result = pilot_options.build_runway_options(
            reading, stale=True, future_clock_skew=False)
        self.assert_unknown_options(result, 'stale-unknown')
        self.assertTrue(result['options']['reading']['stale'])
        self.assertFalse(result['options']['reading']['future_clock_skew'])
        self.assertEqual(result['options']['reading']['measured_at'], OLD_MEASURED)


class PilotRunwayUnknownDataHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie = ''
        self.tenant = self.service.auth.create_tenant('Synthetic A128 Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': EMAIL, 'password': PASSWORD})
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';', 1)[0]
        self.recent = (
            datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()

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

    def insert_corrupt(self, record_id, site_id, measured_at, payload, *,
                       raw_json=None):
        text = raw_json if raw_json is not None else json.dumps(
            payload, allow_nan=True)
        with self.service.pilot_store._lock:
            self.service.pilot_store._db.execute(
                'INSERT INTO pilot_readings VALUES (?,?,?,?,?,?,?,?)',
                (record_id, self.tenant, site_id, measured_at, measured_at,
                 EMAIL, 'manual', text))
            self.service.pilot_store._db.commit()

    def assert_http_finite_200(self, site_id):
        status, payload, headers, raw = self.request(
            f'/api/pilot/sites/{site_id}/runway')
        self.assertEqual(status, 200, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        text = raw.decode('utf-8')
        self.assertNotIn('NaN', text)
        self.assertNotIn('Infinity', text)
        json.loads(text, parse_constant=lambda value: (_ for _ in ()).throw(
            AssertionError(f'non-finite JSON constant {value}')))
        assert_all_numbers_finite(self, payload, site_id)
        for key in ('site_id', 'stale', 'future_clock_skew', 'as_of',
                    'runway', 'headline', 'options'):
            self.assertIn(key, payload)
        return payload

    def test_corrupt_partial_and_nonfinite_rows_degrade_finite_unknown_200(self):
        self.insert_corrupt(
            'rd_a128_nan', 'site-nan-level', self.recent, None,
            raw_json=json.dumps({
                'site_id': 'site-nan-level', 'measured_at': self.recent,
                'tank_capacity_l': 500000, 'fuel_level_l': float('nan'),
                'burn_lph': 4200, 'reserve_l': 50000}, allow_nan=True))
        self.insert_corrupt(
            'rd_a128_inf', 'site-inf-burn', self.recent, None,
            raw_json=json.dumps({
                'site_id': 'site-inf-burn', 'measured_at': self.recent,
                'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                'burn_lph': float('inf'), 'reserve_l': 50000}, allow_nan=True))
        self.insert_corrupt(
            'rd_a128_missing_burn', 'site-missing-burn', self.recent,
            {'site_id': 'site-missing-burn', 'measured_at': self.recent,
             'tank_capacity_l': 500000, 'fuel_level_l': 185000,
             'reserve_l': 50000})
        self.insert_corrupt(
            'rd_a128_missing_tank', 'site-missing-tank', self.recent,
            {'site_id': 'site-missing-tank', 'measured_at': self.recent,
             'fuel_level_l': 185000, 'burn_lph': 4200, 'reserve_l': 50000})
        self.insert_corrupt(
            'rd_a128_partial_delivery', 'site-partial-delivery', self.recent,
            {'site_id': 'site-partial-delivery', 'measured_at': self.recent,
             'tank_capacity_l': 500000, 'fuel_level_l': 185000,
             'burn_lph': 4200, 'reserve_l': 50000,
             'next_delivery_at': MEASURED, 'delivery_confirmed': True})
        self.insert_corrupt(
            'rd_a128_stale_unknown', 'site-stale-unknown', OLD_MEASURED,
            {'site_id': 'site-stale-unknown', 'measured_at': OLD_MEASURED,
             'tank_capacity_l': 500000, 'fuel_level_l': 185000,
             'reserve_l': 50000})

        for site_id in ('site-nan-level', 'site-inf-burn', 'site-missing-burn'):
            with self.subTest(site_id=site_id):
                payload = self.assert_http_finite_200(site_id)
                self.assertTrue(payload['runway']['unknown'])
                self.assertIsNone(payload['runway']['hours_to_reserve'])
                self.assertIsNone(payload['runway']['hours_to_empty'])
                self.assertIsNone(payload['runway']['already_below_reserve'])
                self.assertTrue(payload['options']['unknown'])
                self.assertEqual(payload['options']['items'], [])
                self.assertNotIn('baseline', payload['options'])
                self.assertTrue(payload['headline'].startswith(
                    'Fuel runway unavailable from reading at '))
                self.assertIn('Options: none can be computed', payload['headline'])
                self.assertFalse(payload['stale'])
                self.assertFalse(payload['future_clock_skew'])

        payload = self.assert_http_finite_200('site-missing-tank')
        self.assertFalse(payload['runway'].get('unknown', False))
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(payload['runway']['hours_to_empty'], 44.05)
        self.assertTrue(payload['options']['unknown'])
        self.assertIn('tank_capacity_l', payload['options']['reason'])
        self.assertEqual(payload['options']['items'], [])
        self.assertIn('tank_capacity_l', payload['headline'])
        self.assertIn('Options: none can be computed', payload['headline'])

        payload = self.assert_http_finite_200('site-partial-delivery')
        self.assertTrue(payload['runway']['unknown'])
        self.assertIn('confirmed delivery', payload['runway']['reason'])
        self.assertIsNone(payload['runway']['hours_to_reserve'])
        self.assertTrue(payload['options']['unknown'])
        self.assertEqual(payload['options']['items'], [])
        self.assertIn('Options: none can be computed', payload['headline'])

        payload = self.assert_http_finite_200('site-stale-unknown')
        self.assertTrue(payload['stale'])
        self.assertFalse(payload['future_clock_skew'])
        self.assertTrue(payload['runway']['unknown'])
        self.assertIsNone(payload['runway']['hours_to_reserve'])
        self.assertTrue(payload['options']['unknown'])
        self.assertTrue(payload['options']['reading']['stale'])
        self.assertEqual(payload['options']['items'], [])
        self.assertIn('Options: none can be computed', payload['headline'])


if __name__ == '__main__':
    unittest.main()
