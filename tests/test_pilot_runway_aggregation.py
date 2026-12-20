"""A135 focused proof: pilot runway multi-tank / multi-site aggregation boundaries.

Existing coverage already proves single-reading runway/options arithmetic,
per-site independent delivery/burn/reserve isolation and mixed fresh/stale/
corrupt sites (tests/test_pilot_http.py:417-529; test_pilot_delivery_runway.py:
238-278; test_pilot_burn_schedule_runway.py:248-307; test_pilot_reserve_threshold.py:
299-340; test_pilot_runway_freshness.py:231-295), and one tank/capacity per
reading with no site create/update API (tests/test_pilot_site_lifecycle.py:
108-148; test_pilot_capacity_tank_boundaries.py). This file covers the
unasserted aggregation boundaries only:
- an empty tenant site/reading set returns empty lists/counts and no invented
  aggregate runway/options;
- multiple readings for one site are not summed/aggregated across tanks: the
  latest reading's level/reserve/capacity/burn is used alone, older unknown
  data is ignored by a newer known reading, and a newer unknown reading never
  falls back to an older known value;
- multi-site listing exposes only per-site identity/count/timestamps (no
  aggregate or worst-case runway field), sites stay independent regardless of
  a worst-case or unknown site, and no server-side worst-case selection is
  silently invented.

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

TOKEN = 'm' * 32
PASSWORD = 'correct-horse-A1'
EMAIL_A = 'synthetic-a135-a@example.invalid'
EMAIL_B = 'synthetic-a135-b@example.invalid'


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotRunwayAggregationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc)
        self.tenant_a = self.service.auth.create_tenant('Synthetic Operator A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic Operator B')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD, 'admin')
        self.cookie_a = self.login(EMAIL_A, PASSWORD)
        self.cookie_b = self.login(EMAIL_B, PASSWORD)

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

    def reading_body(self, site_id, measured_at, **overrides):
        body = {
            'site_id': site_id,
            'measured_at': measured_at.isoformat(),
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        body.update(overrides)
        return body

    def add_reading(self, cookie, site_id, measured_at, **overrides):
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings',
            body=self.reading_body(site_id, measured_at, **overrides),
            cookie=cookie)
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def insert_corrupt(self, tenant_id, record_id, site_id, measured_at,
                       payload):
        text = json.dumps(payload)
        with self.service.pilot_store._lock:
            self.service.pilot_store._db.execute(
                'INSERT INTO pilot_readings VALUES (?,?,?,?,?,?,?,?)',
                (record_id, tenant_id, site_id, measured_at.isoformat(),
                 measured_at.isoformat(), EMAIL_A, 'manual', text))
            self.service.pilot_store._db.commit()

    def runway(self, cookie, site_id):
        status, payload, headers, raw = self.request(
            f'/api/pilot/sites/{site_id}/runway', cookie=cookie)
        return status, payload, headers, raw

    def assert_no_nonfinite_json(self, raw):
        text = raw.decode('utf-8')
        self.assertNotIn('NaN', text)
        self.assertNotIn('Infinity', text)
        parsed = json.loads(
            text,
            parse_constant=lambda value: (_ for _ in ()).throw(
                AssertionError(f'non-finite JSON constant {value}')))
        self._walk_finite(parsed)

    def _walk_finite(self, value):
        if isinstance(value, bool) or value is None or isinstance(value, str):
            return
        if isinstance(value, (int, float)):
            self.assertTrue(math.isfinite(value), repr(value))
            return
        if isinstance(value, list):
            for item in value:
                self._walk_finite(item)
        elif isinstance(value, dict):
            for item in value.values():
                self._walk_finite(item)

    def test_empty_tenant_site_set_returns_empty_no_invented_aggregate(self):
        # Tenant B has a user/session but zero readings/sites.
        status, sites, headers, raw = self.request(
            '/api/pilot/sites', cookie=self.cookie_b)
        self.assertEqual(status, 200, sites)
        self.assertEqual(sites, {'items': [], 'count': 0})
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assert_no_nonfinite_json(raw)

        status, readings, _headers, raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_b)
        self.assertEqual(status, 200, readings)
        self.assertEqual(readings, {'items': [], 'count': 0})
        self.assert_no_nonfinite_json(raw)

        status, missing, _headers, _raw = self.runway(
            self.cookie_b, 'synthetic-empty-site')
        self.assertEqual(status, 404)
        self.assertEqual(missing['error'],
                         'No ingested readings for this site')
        for key in ('runway', 'headline', 'options'):
            self.assertNotIn(key, missing)

        status, export, _headers, _raw = self.request(
            '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assertEqual(status, 404)
        self.assertEqual(export['error'], 'No ingested readings found for export')
        # Tenant A data does not leak into empty tenant B listings/summaries.
        self.add_reading(self.cookie_a, 'site-a', self.now - timedelta(hours=2))
        status, again, _headers, raw = self.request(
            '/api/pilot/sites', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(again, {'items': [], 'count': 0})
        self.assert_no_nonfinite_json(raw)

    def test_same_site_multiple_readings_are_not_aggregated_latest_wins(self):
        older_at = self.now - timedelta(hours=3)
        newer_at = self.now - timedelta(hours=1)
        older = self.add_reading(
            self.cookie_a, 'site-two-readings', older_at,
            tank_capacity_l=999999, fuel_level_l=111111, burn_lph=4000,
            reserve_l=11111)
        newer = self.add_reading(
            self.cookie_a, 'site-two-readings', newer_at,
            tank_capacity_l=300000, fuel_level_l=120000, burn_lph=4200,
            reserve_l=40000)
        status, payload, _headers, raw = self.runway(
            self.cookie_a, 'site-two-readings')
        self.assertEqual(status, 200, payload)
        self.assert_no_nonfinite_json(raw)
        self.assertEqual(payload['reading_id'], newer['id'])
        self.assertNotEqual(payload['reading_id'], older['id'])
        # Latest reading alone: (120000 - 40000) / 4200 = 19.05 h; empty 28.57 h;
        # headroom 180000 L; target 48 h needs 40000 + 4200*48 - 120000 = 121600 L.
        self.assertEqual(payload['runway']['hours_to_reserve'], 19.05)
        self.assertEqual(payload['runway']['hours_to_empty'], 28.57)
        self.assertEqual(payload['runway']['assumptions']['fuel_level_l'], 120000.0)
        self.assertEqual(payload['runway']['assumptions']['burn_lph'], 4200.0)
        self.assertEqual(payload['runway']['assumptions']['reserve_l'], 40000.0)
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'], 19.05)
        topup = option(payload, 'emergency_topup')
        self.assertEqual(topup['capacity_headroom_l'], 180000.0)
        self.assertEqual(topup['litres_needed_for_target'], 121600.0)
        # Old reading/tank values must not be summed/aggregated into the result.
        self.assertNotEqual(payload['reading_id'], older['id'])
        self.assertEqual(payload['runway']['assumptions']['fuel_level_l'],
                         120000.0)
        self.assertEqual(payload['runway']['assumptions']['reserve_l'], 40000.0)
        self.assertEqual(topup['capacity_headroom_l'], 180000.0)
        status, sites, _headers, raw = self.request(
            '/api/pilot/sites', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(sites['count'], 1)
        self.assertEqual(sites['items'][0]['site_id'], 'site-two-readings')
        self.assertEqual(sites['items'][0]['reading_count'], 2)
        self.assertEqual(sites['items'][0]['latest_measured_at'],
                         newer['measured_at'])

        # Older unknown/corrupt reading cannot poison a newer valid reading.
        self.insert_corrupt(
            self.tenant_a, 'rd_a135_old_corrupt', 'site-old-unknown', older_at,
            {'site_id': 'site-old-unknown', 'measured_at': older_at.isoformat(),
             'tank_capacity_l': 500000, 'fuel_level_l': 123456,
             'reserve_l': 50000})
        newest = self.add_reading(
            self.cookie_a, 'site-old-unknown', newer_at,
            tank_capacity_l=400000, fuel_level_l=200000, burn_lph=5000,
            reserve_l=50000)
        status, payload, _headers, raw = self.runway(
            self.cookie_a, 'site-old-unknown')
        self.assertEqual(status, 200, payload)
        self.assert_no_nonfinite_json(raw)
        self.assertEqual(payload['reading_id'], newest['id'])
        self.assertEqual(payload['runway']['hours_to_reserve'], 30.0)
        self.assertEqual(payload['runway']['assumptions']['fuel_level_l'],
                         200000.0)
        self.assertEqual(payload['runway']['assumptions']['burn_lph'], 5000.0)
        status, sites, _headers, _raw = self.request(
            '/api/pilot/sites', cookie=self.cookie_a)
        by_site = {item['site_id']: item for item in sites['items']}
        self.assertEqual(by_site['site-old-unknown']['reading_count'], 2)

        # A newer unknown/corrupt reading must NOT fall back to an older known one.
        old_known = self.add_reading(
            self.cookie_a, 'site-new-unknown', older_at,
            tank_capacity_l=500000, fuel_level_l=450000, burn_lph=1000,
            reserve_l=10000)
        self.insert_corrupt(
            self.tenant_a, 'rd_a135_new_corrupt', 'site-new-unknown', newer_at,
            {'site_id': 'site-new-unknown', 'measured_at': newer_at.isoformat(),
             'tank_capacity_l': 500000, 'fuel_level_l': 185000,
             'reserve_l': 50000})
        status, payload, _headers, raw = self.runway(
            self.cookie_a, 'site-new-unknown')
        self.assertEqual(status, 200, payload)
        self.assert_no_nonfinite_json(raw)
        self.assertEqual(payload['reading_id'], 'rd_a135_new_corrupt')
        self.assertTrue(payload['runway']['unknown'])
        self.assertIsNone(payload['runway']['hours_to_reserve'])
        self.assertIsNone(payload['runway']['hours_to_empty'])
        self.assertTrue(payload['options']['unknown'])
        self.assertEqual(payload['options']['items'], [])
        self.assertIn('Options: none can be computed', payload['headline'])
        self.assertNotEqual(payload['reading_id'], old_known['id'])
        self.assertNotEqual(payload['runway']['assumptions'].get('fuel_level_l'),
                            450000.0)

    def test_multi_site_listing_has_no_aggregate_and_runways_are_independent(self):
        measured = self.now - timedelta(hours=1)
        long_site = self.add_reading(
            self.cookie_a, 'site-a', measured,
            tank_capacity_l=500000, fuel_level_l=300000, burn_lph=1000,
            reserve_l=50000)   # 250.0 h runway (lowest urgency)
        short_site = self.add_reading(
            self.cookie_a, 'site-b', measured,
            tank_capacity_l=500000, fuel_level_l=60000, burn_lph=1000,
            reserve_l=50000)   # 10.0 h runway (worst-case known site)
        # site-c has a newer corrupt/unknown reading (later measured_at too).
        corrupt_at = self.now - timedelta(minutes=30)
        self.insert_corrupt(
            self.tenant_a, 'rd_a135_site_c', 'site-c', corrupt_at,
            {'site_id': 'site-c', 'measured_at': corrupt_at.isoformat(),
             'tank_capacity_l': 500000, 'fuel_level_l': 185000,
             'reserve_l': 50000})
        status, sites, _headers, raw = self.request(
            '/api/pilot/sites', cookie=self.cookie_a)
        self.assertEqual(status, 200, sites)
        self.assert_no_nonfinite_json(raw)
        self.assertEqual(set(sites), {'items', 'count'})
        self.assertEqual(sites['count'], 3)
        # Deterministic alphabetical site list, not worst-case runway ordering.
        self.assertEqual([item['site_id'] for item in sites['items']],
                         ['site-a', 'site-b', 'site-c'])
        for item in sites['items']:
            self.assertEqual(set(item),
                             {'site_id', 'reading_count',
                              'latest_measured_at', 'latest_imported_at'})
            self.assertEqual(item['reading_count'], 1)
        raw_text = raw.decode('utf-8')
        for forbidden in ('worst', 'aggregate', 'total_fuel', 'minimum_runway',
                          'hours_to_reserve', 'runway'):
            self.assertNotIn(forbidden, raw_text.lower())
        self.assertNotIn(long_site['id'], raw_text)
        self.assertNotIn(short_site['id'], raw_text)

        status, a_payload, _headers, a_raw = self.runway(self.cookie_a, 'site-a')
        self.assertEqual(status, 200, a_payload)
        self.assert_no_nonfinite_json(a_raw)
        self.assertEqual(a_payload['reading_id'], long_site['id'])
        self.assertEqual(a_payload['runway']['hours_to_reserve'], 250.0)
        self.assertEqual(a_payload['options']['baseline']['hours_to_reserve'],
                         250.0)
        self.assertEqual(option(a_payload, 'emergency_topup')['litres'], 0.0)

        status, b_payload, _headers, b_raw = self.runway(self.cookie_a, 'site-b')
        self.assertEqual(status, 200, b_payload)
        self.assert_no_nonfinite_json(b_raw)
        self.assertEqual(b_payload['reading_id'], short_site['id'])
        self.assertEqual(b_payload['runway']['hours_to_reserve'], 10.0)
        self.assertEqual(b_payload['options']['baseline']['hours_to_reserve'], 10.0)
        # Top-up target 48 h uses site-b's own reserve/level:
        # 50000 + 1000*48 - 60000 = 38000 L; capacity headroom 440000 L.
        b_topup = option(b_payload, 'emergency_topup')
        self.assertEqual(b_topup['litres_needed_for_target'], 38000.0)
        self.assertEqual(b_topup['capacity_headroom_l'], 440000.0)
        self.assertEqual(b_topup['hours_to_reserve'], 48.0)
        # Site-b (worst-case) response never mixes site-a/site-c values or IDs.
        self.assertEqual(b_payload['reading_id'], short_site['id'])
        self.assertNotEqual(b_payload['reading_id'], long_site['id'])
        self.assertNotEqual(b_payload['reading_id'], 'rd_a135_site_c')
        self.assertEqual(b_payload['runway']['assumptions']['fuel_level_l'],
                         60000.0)
        self.assertEqual(b_payload['runway']['assumptions']['reserve_l'], 50000.0)

        status, c_payload, _headers, c_raw = self.runway(self.cookie_a, 'site-c')
        self.assertEqual(status, 200, c_payload)
        self.assert_no_nonfinite_json(c_raw)
        self.assertEqual(c_payload['reading_id'], 'rd_a135_site_c')
        self.assertTrue(c_payload['runway']['unknown'])
        self.assertIsNone(c_payload['runway']['hours_to_reserve'])
        self.assertTrue(c_payload['options']['unknown'])
        self.assertEqual(c_payload['options']['items'], [])
        self.assertFalse(c_payload['stale'])
        self.assertIn('Options: none can be computed', c_payload['headline'])
        # Known sites remain unchanged after reading the unknown site.
        status, a_again, _headers, _raw = self.runway(self.cookie_a, 'site-a')
        self.assertEqual(status, 200)
        self.assertEqual(
            {key: value for key, value in a_again.items() if key != 'as_of'},
            {key: value for key, value in a_payload.items() if key != 'as_of'})
        status, b_again, _headers, _raw = self.runway(self.cookie_a, 'site-b')
        self.assertEqual(status, 200)
        self.assertEqual(
            {key: value for key, value in b_again.items() if key != 'as_of'},
            {key: value for key, value in b_payload.items() if key != 'as_of'})


if __name__ == '__main__':
    unittest.main()
