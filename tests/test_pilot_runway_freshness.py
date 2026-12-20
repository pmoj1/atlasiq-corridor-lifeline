"""A90 focused proof: pilot runway freshness/staleness boundaries.

Existing tests cover stale/fresh basic flags, future rejection and unknown
runway arithmetic. This file covers the previously unasserted boundaries only:
- exact 24 h freshness threshold vs one microsecond beyond it, including
  headline/options stale warnings for every option;
- future-dated policy boundary (tolerated small skew flagged future+stale,
  strict cutoff rejection, future-only/missing sites stay 404 with no invented
  headline/options);
- mixed fresh + stale + corrupt sites in one tenant stay isolated, stale
  hours are labelled and not extrapolated from the current clock;
- corrupt/unknown stored reading returns an explicit unknown headline and no
  numeric options.

Synthetic temp SQLite/loopback only; no real data, secrets, deployment,
provider calls or package installs.
"""
from datetime import datetime, timedelta, timezone
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

TOKEN = 'v' * 32
PASSWORD = 'correct-horse-A1'
EMAIL = 'synthetic-a90@example.invalid'



class PilotRunwayFreshnessBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        now = self.now

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now if tz is not None else now.replace(tzinfo=None)

        self.frozen_datetime = FrozenDateTime
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant = self.service.auth.create_tenant('Synthetic A90 Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': EMAIL, 'password': PASSWORD}, cookie='')
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';', 1)[0]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, cookie=None, extra=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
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

    def add_reading(self, site_id, measured_at, **overrides):
        body = {
            'site_id': site_id,
            'measured_at': measured_at,
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        body.update(overrides)
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings', body=body)
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def runway(self, site_id):
        with patch('corridor_lifeline.mining_server.datetime', self.frozen_datetime):
            status, payload, headers, _raw = self.request(
                f'/api/pilot/sites/{site_id}/runway')
        return status, payload, headers

    def assert_all_options_flag(self, payload, data_token, assumption_token=None):
        items = payload['options']['items']
        self.assertEqual(len(items), 5)
        assumption_token = assumption_token or data_token
        for option in items:
            joined = ' '.join(option['data_still_needed']).lower()
            self.assertIn(data_token, joined, option['id'])
            self.assertIn(assumption_token, ' '.join(option['assumptions']).lower(),
                          option['id'])

    def test_exact_24h_threshold_and_beyond_stale_headline_options_honest(self):
        at_threshold = (self.now - timedelta(hours=24)).isoformat()
        beyond = (self.now - timedelta(hours=24, microseconds=1)).isoformat()
        old = (self.now - timedelta(hours=48)).isoformat()
        reading_at = self.add_reading('site-threshold', at_threshold)
        reading_beyond = self.add_reading('site-beyond', beyond)
        reading_old = self.add_reading('site-old', old, fuel_level_l=100000)

        status, at_payload, _ = self.runway('site-threshold')
        self.assertEqual(status, 200, at_payload)
        self.assertEqual(at_payload['measured_at'], at_threshold)
        self.assertEqual(at_payload['reading_id'], reading_at['id'])
        self.assertFalse(at_payload['stale'], 'exactly 24 h old is not beyond the threshold')
        self.assertFalse(at_payload['future_clock_skew'])
        self.assertNotIn('stale reading (>24 h old)', at_payload['headline'])
        self.assertFalse(at_payload['options']['reading']['stale'])
        for option in at_payload['options']['items']:
            self.assertNotIn('stale', ' '.join(option['data_still_needed']).lower())
            self.assertNotIn('stale reading', ' '.join(option['assumptions']).lower())

        for site_id, expected_id in (('site-beyond', reading_beyond['id']),
                                     ('site-old', reading_old['id'])):
            with self.subTest(site_id=site_id):
                status, payload, _ = self.runway(site_id)
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload['reading_id'], expected_id)
                self.assertTrue(payload['stale'])
                self.assertFalse(payload['future_clock_skew'])
                self.assertIn('stale reading (>24 h old) — verify or add a newer reading',
                              payload['headline'])
                self.assertTrue(payload['options']['reading']['stale'])
                self.assertFalse(payload['options']['reading']['future_clock_skew'])
                self.assertIn('reserve breach in', payload['headline'])
                self.assert_all_options_flag(payload, 'stale')
                # Hours are arithmetic from measured_at, never decremented by age.
                self.assertEqual(payload['options']['baseline']['hours_to_reserve'],
                                 payload['runway']['hours_to_reserve'])
                expected_hours = round(
                    (payload['runway']['assumptions']['fuel_level_l']
                     - payload['runway']['assumptions']['reserve_l'])
                    / payload['runway']['assumptions']['burn_lph'], 2)
                self.assertEqual(payload['runway']['hours_to_reserve'], expected_hours)
                self.assertEqual(payload['options']['parameters']['topup_litres'], None)
        
    def test_future_policy_boundary_and_absent_readings_never_invent_data(self):
        # No readings at all -> generic 404, no headline/options/runway invented.
        status, missing, headers = self.runway('never-loaded')
        self.assertEqual(status, 404)
        self.assertEqual({k: v for k, v in missing.items() if k != 'request_id'},
                         {'error': 'No ingested readings for this site'})
        self.assertEqual(set(missing), {'error', 'request_id'})
        self.assertNotIn('headline', missing)
        self.assertNotIn('options', missing)
        self.assertNotIn('runway', missing)
        self.assertIsNone(headers.get('Set-Cookie'))

        # Within tolerance: accepted, explicitly flagged future + stale.
        near = (self.now + timedelta(seconds=60)).isoformat()
        near_reading = self.add_reading('site-future-near', near)
        status, payload, _ = self.runway('site-future-near')
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['reading_id'], near_reading['id'])
        self.assertTrue(payload['future_clock_skew'])
        self.assertTrue(payload['stale'])
        self.assertIn('reading timestamp is in the future — verify the timestamp',
                      payload['headline'])
        self.assertNotIn('stale reading (>24 h old)', payload['headline'])
        self.assertTrue(payload['options']['reading']['future_clock_skew'])
        self.assertTrue(payload['options']['reading']['stale'])
        self.assert_all_options_flag(payload, 'verify the reading timestamp', 'future')

        # Far future is rejected atomically by manual ingestion and never stored.
        far = (self.now + timedelta(seconds=310)).isoformat()
        status, rejected, _headers, _raw = self.request('/api/pilot/readings', body={
            'site_id': 'site-future-far', 'measured_at': far,
            'tank_capacity_l': 500000, 'fuel_level_l': 185000,
            'burn_lph': 4200, 'reserve_l': 50000})
        self.assertEqual(status, 422, rejected)
        self.assertIn('measured_at cannot be more than 5 minutes in the future',
                      json.dumps(rejected))
        status, payload, _ = self.runway('site-future-far')
        self.assertEqual(status, 404)
        self.assertEqual(payload['error'], 'No ingested readings for this site')

        # Strict > cutoff boundary (fixed cutoff for determinism): equal accepted,
        # one microsecond beyond rejected.
        cutoff_dt = self.now + timedelta(seconds=120)
        cutoff = cutoff_dt.isoformat(timespec='microseconds')
        with patch('corridor_lifeline.mining_server.observation_cutoff',
                   return_value=cutoff):
            status, accepted, _h, _r = self.request('/api/pilot/readings', body={
                'site_id': 'site-cutoff-equal', 'measured_at': cutoff,
                'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                'burn_lph': 4200, 'reserve_l': 50000})
            self.assertEqual(status, 201, accepted)
            beyond = (cutoff_dt + timedelta(microseconds=1)).isoformat(
                timespec='microseconds')
            status, rejected, _h, _r = self.request('/api/pilot/readings', body={
                'site_id': 'site-cutoff-beyond', 'measured_at': beyond,
                'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                'burn_lph': 4200, 'reserve_l': 50000})
            self.assertEqual(status, 422, rejected)
        # Equal-cutoff reading is accepted and still explicitly flagged future+stale.
        status, payload, _ = self.runway('site-cutoff-equal')
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload['future_clock_skew'])
        self.assertTrue(payload['stale'])
        self.assertIn('reading timestamp is in the future', payload['headline'])
        status, payload, _ = self.runway('site-cutoff-beyond')
        self.assertEqual(status, 404)

    def test_mixed_fresh_stale_and_corrupt_sites_are_isolated(self):
        fresh_at = (self.now - timedelta(hours=1)).isoformat()
        stale_at = (self.now - timedelta(hours=48)).isoformat()
        fresh = self.add_reading('site-fresh', fresh_at)
        stale = self.add_reading('site-stale', stale_at, fuel_level_l=100000)
        # Corrupt/unknown legacy row: measured_at present, required values missing.
        corrupt_at = '2020-01-01T00:00:00+00:00'
        with self.service.pilot_store._lock:
            self.service.pilot_store._db.execute(
                'INSERT INTO pilot_readings VALUES (?,?,?,?,?,?,?,?)',
                ('rd_corrupt_a90', self.tenant, 'site-corrupt', corrupt_at,
                 corrupt_at, EMAIL, 'manual',
                 json.dumps({'site_id': 'site-corrupt', 'measured_at': corrupt_at})))
            self.service.pilot_store._db.commit()

        with patch('corridor_lifeline.mining_server.datetime', self.frozen_datetime):
            status, sites, _headers, _raw = self.request('/api/pilot/sites')
            self.assertEqual(status, 200, sites)
            by_site = {item['site_id']: item for item in sites['items']}
            self.assertEqual(set(by_site),
                             {'site-fresh', 'site-stale', 'site-corrupt'})
            self.assertEqual(by_site['site-fresh']['latest_measured_at'], fresh_at)
            self.assertEqual(by_site['site-stale']['latest_measured_at'], stale_at)
            self.assertEqual(by_site['site-corrupt']['latest_measured_at'], corrupt_at)
            self.assertEqual(by_site['site-fresh']['reading_count'], 1)
            self.assertEqual(by_site['site-stale']['reading_count'], 1)
            self.assertEqual(by_site['site-corrupt']['reading_count'], 1)

        status, fresh_payload, _ = self.runway('site-fresh')
        self.assertEqual(status, 200, fresh_payload)
        self.assertEqual(fresh_payload['reading_id'], fresh['id'])
        self.assertFalse(fresh_payload['stale'])
        self.assertNotIn('stale reading', fresh_payload['headline'])
        self.assertEqual(fresh_payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(fresh_payload['options']['baseline']['hours_to_reserve'], 32.14)
        for option in fresh_payload['options']['items']:
            self.assertNotIn('stale', ' '.join(option['data_still_needed']).lower())

        status, stale_payload, _ = self.runway('site-stale')
        self.assertEqual(status, 200, stale_payload)
        self.assertEqual(stale_payload['reading_id'], stale['id'])
        self.assertTrue(stale_payload['stale'])
        self.assertIn('stale reading (>24 h old)', stale_payload['headline'])
        self.assertEqual(stale_payload['runway']['hours_to_reserve'], 11.9)
        self.assertEqual(stale_payload['options']['baseline']['hours_to_reserve'], 11.9)
        self.assertNotEqual(stale_payload['reading_id'], fresh_payload['reading_id'])
        self.assert_all_options_flag(stale_payload, 'stale')

        status, corrupt_payload, _ = self.runway('site-corrupt')
        self.assertEqual(status, 200, corrupt_payload)
        self.assertEqual(corrupt_payload['reading_id'], 'rd_corrupt_a90')
        self.assertTrue(corrupt_payload['stale'])
        self.assertTrue(corrupt_payload['runway']['unknown'])
        self.assertIsNone(corrupt_payload['runway']['hours_to_reserve'])
        self.assertIsNone(corrupt_payload['runway']['hours_to_empty'])
        self.assertTrue(corrupt_payload['headline'].startswith(
            f'Fuel runway unavailable from reading at {corrupt_at}:'))
        self.assertIn('Options: none can be computed', corrupt_payload['headline'])
        self.assertTrue(corrupt_payload['options']['unknown'])
        self.assertEqual(corrupt_payload['options']['items'], [])
        self.assertNotIn('hours_to_reserve', corrupt_payload['options'])
        # Fresh site remains unaffected after reading the stale/corrupt sites.
        status, fresh_again, _ = self.runway('site-fresh')
        self.assertEqual(status, 200)
        self.assertEqual(fresh_again, fresh_payload)


if __name__ == '__main__':
    unittest.main()
