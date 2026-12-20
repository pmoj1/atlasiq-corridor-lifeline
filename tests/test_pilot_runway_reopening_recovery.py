"""A193 focused proof: corridor reopening + pilot runway/options recovery honesty.

Audit summary (existing coverage cited, not duplicated here):
- Legacy legacy corridor closure score exists only in ``corridor_lifeline/engine.py:34-43``
  (``rail_status='closed'`` -> 100 rail points, CRITICAL; ``open`` -> 0);
  ``tests/test_lifeline.py:32-42`` proves a closed fixture is critical/capped
  and different 2022 reopening fixture is open 0; ``:56-61`` stale/future feed
  never low/current closure.
- A173 ``tests/test_pilot_closure_delivery_runway.py:151-225`` proves legacy
  closed-corridor state is isolated from pilot readings/options and late
  confirmed delivery is not counted as baseline extension; :227-362 proves
  clamped/cap extension, unconfirmed never extends and closure/route timing
  wording in bring/combined assumptions/data_still_needed.
- A94 ``tests/test_pilot_delivery_runway.py:129-332`` proves confirmed/
  unconfirmed/late/at-measurement delivery policy; A157
  ``tests/test_pilot_runway_stale_data.py:174-...`` proves stale/fresh flags,
  assumptions and tenant isolation; A128 ``tests/test_pilot_runway_unknown_data.py:315-...``
  proves corrupt/partial/nonfinite stored rows degrade finite unknown 200.
- Pilot schema has no corridor closure input/status/forecast
  (``fuel_ingestion.py:22-28`` TEMPLATE_HEADER; ``mining_server.py:774-803``
  pilot_runway builds only reading/options; docs ``pilot-api-wiring.md:75``,
  ``pilot-mode-ui.md:52,78``, ``pilot-claims-register.md:17-18,24``).

Uncovered gap proven here: no existing test drives the same synthetic legacy
corridor inputs closed -> reopened and proves (a) legacy score recovers exactly
to its pre-closure values with zero residual rail penalty, and (b) pilot
runway/options payloads for the same inputs are byte-identical
pre-closure/during-closure/after-reopening, with no stale closure penalty or
invented delivery, while stale/corrupt-unknown stored data still degrades
honestly and strict JSON contains no NaN/Infinity after reopening.

Synthetic temp SQLite/loopback only; no real data, secrets, deployment,
provider calls or package installs.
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

from corridor_lifeline import engine
from corridor_lifeline.mining_server import MiningService

TOKEN = 'r' * 32
PASSWORD = 'correct-horse-A193'
EMAIL = 'synthetic-a193@example.invalid'
CLOSURE_ASSUMPTION = (
    "Corridor/road closure status, route availability and actual transport "
    "timing are not modelled; delivery timing is conditional on "
    "supplier/transporter confirmation"
)


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotRunwayReopeningRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(
            self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.recent = (self.now - timedelta(hours=1)).isoformat()
        self.stale_measured = (self.now - timedelta(hours=48)).isoformat()
        self.tenant = self.service.auth.create_tenant('Synthetic A193 Tenant')
        self.service.auth.create_user(
            self.tenant, EMAIL, PASSWORD, 'admin')
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': EMAIL, 'password': PASSWORD})
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';', 1)[0]

        # Fresh reading with NO delivery fields: reopening/recovery must not
        # invent a delivery or retain any closure penalty.
        self.add_reading('site-reopen', self.recent, level=185000)
        # Stale reading: still stale/unknown honesty after reopening.
        self.add_reading('site-reopen-stale', self.stale_measured, level=100000)
        # Corrupt stored rows (missing burn; NaN fuel) for finite unknown JSON.
        self.insert_corrupt(
            'rd_a193_missing', 'site-reopen-missing', self.recent,
            {'site_id': 'site-reopen-missing', 'measured_at': self.recent,
             'tank_capacity_l': 500000, 'fuel_level_l': 185000,
             'reserve_l': 50000})
        self.insert_corrupt(
            'rd_a193_nan', 'site-reopen-nan', self.recent, None,
            raw_json=json.dumps({
                'site_id': 'site-reopen-nan', 'measured_at': self.recent,
                'tank_capacity_l': 500000, 'fuel_level_l': float('nan'),
                'burn_lph': 4200, 'reserve_l': 50000}, allow_nan=True))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if getattr(self, 'cookie', ''):
            headers['Cookie'] = self.cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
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

    def add_reading(self, site_id, measured_at, *, level=185000,
                    capacity=500000, burn=4200, reserve=50000):
        status, payload, headers, _raw = self.request(
            '/api/pilot/readings', body={
                'site_id': site_id, 'measured_at': measured_at,
                'tank_capacity_l': capacity, 'fuel_level_l': level,
                'burn_lph': burn, 'reserve_l': reserve})
        self.assertEqual(status, 201, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        return payload['reading']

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

    def legacy_score(self, status, *, now=None):
        config = {'corridor': 'Synthetic reopening corridor',
                  'warning_keywords': ['Synthetic']}
        feeds = [
            {'source': 'synthetic-weather', 'name': 'Synthetic weather',
             'kind': 'weather', 'health': 'ok',
             'data': {'station': 'Synthetic', 'rain_since_9am_mm': 50}},
            {'source': 'synthetic-warnings', 'name': 'Synthetic warnings',
             'kind': 'warnings', 'health': 'ok',
             'data': {'items': [{
                 'title': 'Severe Weather Warning for Synthetic',
                 'description': 'Synthetic warning', 'url': 'https://example.invalid/w'}]}},
            {'source': 'synthetic-rail', 'name': 'Synthetic rail',
             'kind': 'rail', 'health': 'ok',
             'data': {'status': status,
                      'summary': f'Synthetic rail corridor {status}',
                      'source_url': 'https://example.invalid/rail'}},
        ]
        return engine.score(config, feeds, now or self.now)

    def runway(self, site_id, query=''):
        suffix = ('?' + query) if query else ''
        status, payload, headers, raw = self.request(
            f'/api/pilot/sites/{site_id}/runway{suffix}')
        self.assertEqual(status, 200, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        text = raw.decode('utf-8')
        # Strict JSON: no NaN/Infinity tokens ever leak in any state.
        for token in ('NaN', 'Infinity', '-Infinity'):
            self.assertNotIn(token, text)
        json.loads(text, parse_constant=lambda value: (_ for _ in ()).throw(
            AssertionError(f'non-finite JSON constant {value}')))
        return payload, text

    def normalized(self, payload):
        value = copy.deepcopy(payload)
        value.pop('as_of', None)
        return value

    def assert_no_legacy_closure_leak(self, raw_text):
        for marker in ('rail_status', 'Synthetic reopening corridor',
                       'synthetic-rail', 'CRITICAL', 'closure_penalty'):
            self.assertNotIn(marker, raw_text)

    def test_legacy_closed_reopens_to_pre_closure_and_pilot_runway_options_exact(self):
        pre_legacy = self.legacy_score('open')
        closed_legacy = self.legacy_score('closed')
        self.assertEqual(closed_legacy['rail_status'], 'closed')
        self.assertEqual(closed_legacy['components']['rail'], 100)
        self.assertEqual((closed_legacy['score'], closed_legacy['level']),
                         (100, 'CRITICAL'))
        self.assertEqual(pre_legacy['rail_status'], 'open')
        self.assertEqual(pre_legacy['components'],
                         {'rainfall': 25, 'warnings': 30, 'rail': 0})
        self.assertEqual((pre_legacy['score'], pre_legacy['level']),
                         (55, 'HIGH'))
        self.assertEqual(pre_legacy['issues'], [])

        queries = (
            '',
            'delivery_advance_hours=4&safety_buffer_hours=6'
            '&burn_reduction_pct=25&topup_litres=10000'
            '&target_runway_hours=48',
        )
        pre_payloads = {}
        for query in queries:
            payload, raw = self.runway('site-reopen', query)
            self.assert_no_legacy_closure_leak(raw)
            self.assertEqual(payload['tenant_id'], self.tenant)
            self.assertFalse(payload['stale'])
            self.assertFalse(payload['future_clock_skew'])
            self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
            self.assertEqual(payload['runway']['hours_to_empty'], 44.05)
            self.assertNotIn('hours_to_reserve_with_confirmed_delivery',
                             payload['runway'])
            self.assertFalse(payload['runway']['assumptions']
                             ['confirmed_delivery_counted'])
            self.assertEqual(payload['options']['baseline']
                             ['hours_to_reserve'], 32.14)
            self.assertEqual(len(payload['options']['items']), 5)
            bring = option(payload, 'bring_delivery_forward')
            self.assertFalse(bring['available'])
            self.assertEqual(bring['status'], 'unavailable_missing_delivery')
            self.assertIn('not modelled — next delivery time/quantity not supplied',
                          bring['summary'])
            for key in ('delivery_litres', 'modelled_arrival_hours',
                        'modelled_arrival_at', 'delivery_confirmed',
                        'conditional_on_unconfirmed_delivery',
                        'scheduled_delivery_hours'):
                self.assertNotIn(key, bring)
            self.assertTrue(any('Add next_delivery_at and next_delivery_l' in text
                                for text in bring['data_still_needed']))
            self.assertIn(CLOSURE_ASSUMPTION, bring['assumptions'])
            combined = option(payload, 'combined_delivery_and_burn_reduction')
            self.assertFalse(combined['available'])
            self.assertEqual(combined['status'], 'unavailable_missing_delivery')
            self.assertNotIn('delivery_litres', combined)
            self.assertIn(CLOSURE_ASSUMPTION, combined['assumptions'])
            pre_payloads[query] = payload

        # During legacy corridor closure pilot runway/options for same inputs
        # are identical (no stale closure penalty or invented delivery).
        during_payloads = {}
        for query in queries:
            payload, raw = self.runway('site-reopen', query)
            self.assert_no_legacy_closure_leak(raw)
            self.assertEqual(self.normalized(payload),
                             self.normalized(pre_payloads[query]))
            during_payloads[query] = payload

        # Reopen the closed corridor with the same synthetic inputs: legacy
        # score recovers exactly to pre-closure values (zero rail penalty),
        # and pilot runway/options remain exactly the pre-closure values.
        reopened_legacy = self.legacy_score('open')
        self.assertEqual(reopened_legacy, pre_legacy)
        self.assertEqual(reopened_legacy['components']['rail'], 0)
        self.assertEqual(reopened_legacy['rail_status'], 'open')
        self.assertNotIn('closed', json.dumps(reopened_legacy).lower())
        for query in queries:
            payload, raw = self.runway('site-reopen', query)
            self.assert_no_legacy_closure_leak(raw)
            self.assertEqual(self.normalized(payload),
                             self.normalized(pre_payloads[query]))
            self.assertEqual(self.normalized(payload),
                             self.normalized(during_payloads[query]))
            self.assertEqual(payload['headline'], pre_payloads[query]['headline'])
            self.assertEqual(payload['options'], pre_payloads[query]['options'])
            json.dumps(payload, allow_nan=False)

    def test_stale_and_unknown_degrade_honestly_across_reopening_no_nan_inf(self):
        # Initial reopen baseline: closed -> reopened legacy sequence; pilot
        # stale/unknown data must not become fresh or invent numbers.
        self.assertEqual(self.legacy_score('closed')['rail_status'], 'closed')
        self.assertEqual(self.legacy_score('open')['rail_status'], 'open')

        stale_pre, stale_raw_pre = self.runway(
            'site-reopen-stale', 'delivery_advance_hours=4')
        self.assertTrue(stale_pre['stale'])
        self.assertFalse(stale_pre['future_clock_skew'])
        self.assertEqual(stale_pre['runway']['hours_to_reserve'], 11.9)
        self.assertIn('stale reading (>24 h old) — verify or add a newer reading',
                      stale_pre['headline'])
        self.assertNotIn('all-clear', stale_pre['headline'].lower())
        for item in stale_pre['options']['items']:
            self.assertIn('Reading is stale (>24 h old)', ' '.join(item['assumptions']))
            self.assertTrue(any('stale' in text.lower()
                                for text in item['data_still_needed']))
        self.assert_no_legacy_closure_leak(stale_raw_pre)

        missing_pre, missing_raw_pre = self.runway('site-reopen-missing')
        self.assertTrue(missing_pre['runway']['unknown'])
        self.assertTrue(missing_pre['options']['unknown'])
        self.assertEqual(missing_pre['options']['items'], [])
        self.assertIsNone(missing_pre['runway']['hours_to_reserve'])
        self.assertIsNone(missing_pre['runway']['hours_to_empty'])
        self.assertIn('Options: none can be computed', missing_pre['headline'])
        self.assertFalse(missing_pre['stale'])
        self.assert_no_legacy_closure_leak(missing_raw_pre)

        nan_pre, nan_raw_pre = self.runway('site-reopen-nan')
        self.assertTrue(nan_pre['runway']['unknown'])
        self.assertTrue(nan_pre['options']['unknown'])
        self.assertEqual(nan_pre['options']['items'], [])
        self.assertIsNone(nan_pre['runway']['hours_to_reserve'])
        self.assertIsNone(nan_pre['runway']['assumptions']['fuel_level_l'])
        self.assert_no_legacy_closure_leak(nan_raw_pre)
        self.assertNotIn('NaN', nan_raw_pre)

        # Closing then reopening the legacy corridor again leaves all three
        # degraded payloads byte-for-byte identical (excluding as_of), no
        # invented delivery/recovery, no stale closure penalty, no NaN/Inf.
        self.assertEqual(self.legacy_score('closed')['components']['rail'], 100)
        self.assertEqual(self.legacy_score('open')['components']['rail'], 0)
        for site_id, query, pre in (
                ('site-reopen-stale', 'delivery_advance_hours=4', stale_pre),
                ('site-reopen-missing', '', missing_pre),
                ('site-reopen-nan', '', nan_pre)):
            with self.subTest(site_id=site_id):
                payload, raw = self.runway(site_id, query)
                self.assert_no_legacy_closure_leak(raw)
                self.assertEqual(self.normalized(payload),
                                 self.normalized(pre))
                self.assertNotIn('hours_to_reserve_with_confirmed_delivery',
                                 payload.get('runway', {}))
                self.assertIsInstance(
                    json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(
                        AssertionError(value))), dict)
                json.dumps(payload, allow_nan=False)
                if site_id == 'site-reopen-stale':
                    self.assertTrue(payload['stale'])
                    self.assertIn('stale reading (>24 h old)', payload['headline'])
                else:
                    self.assertTrue(payload['runway']['unknown'])
                    self.assertTrue(payload['options']['unknown'])
                    self.assertEqual(payload['options']['items'], [])


if __name__ == '__main__':
    unittest.main()
