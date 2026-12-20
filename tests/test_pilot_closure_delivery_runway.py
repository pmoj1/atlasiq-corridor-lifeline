"""A173 focused proof: corridor-closure context + confirmed-delivery runway/options honesty.

Audit summary (already covered elsewhere, not duplicated here):
- A94 ``tests/test_pilot_delivery_runway.py:129-332``: confirmed future
  delivery extension/timing/magnitude and capacity cap, unconfirmed/pending
  never silently extending baseline runway, tenant/site isolation, delivery
  before measurement rejected, at-measurement counted once, late delivery
  after breach not counted in baseline runway.
- A168 ``tests/test_pilot_delivery_idempotency.py:163-...``: recording same
  confirmed delivery twice does not double-count runway/options.
- A157 ``tests/test_pilot_runway_stale_data.py:174-...`` and option invariants
  ``tests/test_pilot_options*.py`` / ``test_pilot_runway_monotonicity.py``:
  stale/fresh flags, reserve threshold, delivery arithmetic boundaries.
- Legacy closed-corridor status exists only in ``corridor_lifeline/engine.py:40``
  (``rail_status='closed'`` -> 100 rail points, CRITICAL) and is not a pilot
  reading/runway/options input: ``fuel_ingestion.TEMPLATE_HEADER`` has no
  closure column, ``mining_server.pilot_runway`` builds only reading/options,
  and docs ``pilot-api-wiring.md:75`` / ``pilot-mode-ui.md:52,78`` state the
  pilot has no closure forecast and corridor status is not connected.

Uncovered gaps proven here over synthetic temp SQLite/loopback HTTP:
- legacy closed-corridor state is isolated from pilot runway/options and
  never turns late confirmed delivery after reserve into a baseline extension;
  pilot response contains no legacy corridor/closure status claims;
- delivery advance greater than scheduled arrival clamps to measured_at and
  extends exactly once with tank-capacity cap; options assumptions/data-needed
  honestly flag corridor/road closure + route/timing not modelled;
- unconfirmed delivery never extends baseline runway even when clamped/capped
  and options stay conditional with closure/route timing disclosures;
- near-reserve latest-safe-arrival already passed is flagged honestly.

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

from corridor_lifeline import engine, fuel_ingestion
from corridor_lifeline.mining_server import MiningService

TOKEN = 'c' * 32
PASSWORD_A = 'correct-horse-A1'
EMAIL_A = 'synthetic-a173-a@example.invalid'
CLOSURE_ASSUMPTION = (
    "Corridor/road closure status, route availability and actual transport "
    "timing are not modelled; delivery timing is conditional on "
    "supplier/transporter confirmation"
)
CLOSURE_NEEDED = (
    "Confirm corridor/road closure status, route availability and delivery "
    "timing with the supplier/transporter (not modelled)"
)


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotClosureDeliveryRunwayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.measured = (self.now - timedelta(hours=1)).isoformat()
        self.measured_dt = datetime.fromisoformat(self.measured)
        self.tenant = self.service.auth.create_tenant('Synthetic A173 Tenant')
        self.service.auth.create_user(self.tenant, EMAIL_A, PASSWORD_A, 'admin')
        self.cookie = self.login()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, cookie='', method=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method=method or ('POST' if data is not None else 'GET'))
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw), resp.headers, raw
        return resp.status, raw, resp.headers, raw

    def login(self):
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': EMAIL_A, 'password': PASSWORD_A})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def reading_body(self, site_id, *, delivery_at=None, delivery_l=None,
                     confirmed=False, level=185000, capacity=500000,
                     burn=4200, reserve=50000):
        body = {
            'site_id': site_id,
            'measured_at': self.measured,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }
        if delivery_at is not None:
            body['next_delivery_at'] = delivery_at
            body['next_delivery_l'] = delivery_l
            body['delivery_confirmed'] = confirmed
        return body

    def add_reading(self, body):
        status, payload, headers, _raw = self.request(
            '/api/pilot/readings', body=body, cookie=self.cookie)
        self.assertEqual(status, 201, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        return payload['reading']

    def runway(self, site_id, query=''):
        suffix = ('?' + query) if query else ''
        status, payload, headers, raw = self.request(
            f'/api/pilot/sites/{site_id}/runway{suffix}', cookie=self.cookie)
        self.assertEqual(status, 200, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        return payload, raw.decode('utf-8')

    def assert_closure_timing_honesty(self, option_payload):
        self.assertIn(CLOSURE_ASSUMPTION, option_payload['assumptions'])
        self.assertIn(CLOSURE_NEEDED, option_payload['data_still_needed'])

    def test_closed_legacy_corridor_context_isolated_from_pilot_late_delivery(self):
        # Synthetic legacy corridor-closure state: rail_status closed drives
        # legacy score CRITICAL/100. This is separate from pilot reading/options.
        legacy_config = {'corridor': 'Synthetic closed corridor',
                         'warning_keywords': ['Synthetic']}
        legacy_feeds = [
            {'source': 'synthetic-weather', 'name': 'Synthetic weather',
             'kind': 'weather', 'health': 'ok',
             'data': {'station': 'Synthetic', 'rain_since_9am_mm': 25}},
            {'source': 'synthetic-warnings', 'name': 'Synthetic warnings',
             'kind': 'warnings', 'health': 'ok', 'data': {'items': []}},
            {'source': 'synthetic-rail', 'name': 'Synthetic rail',
             'kind': 'rail', 'health': 'ok',
             'data': {'status': 'closed', 'summary': 'Synthetic corridor closed',
                      'source_url': 'https://example.invalid/rail'}},
        ]
        legacy = engine.score(legacy_config, legacy_feeds, self.now)
        self.assertEqual(legacy['rail_status'], 'closed')
        self.assertEqual((legacy['score'], legacy['level']), (100, 'CRITICAL'))

        # Confirmed delivery is scheduled at measured+40h, after the 32.14h
        # reserve breach. Under the closed legacy-corridor context the pilot
        # still must not count it in baseline runway as saving fuel.
        late = (self.measured_dt + timedelta(hours=40)).isoformat()
        reading = self.add_reading(self.reading_body(
            'site-closed', delivery_at=late, delivery_l=120000, confirmed=True))
        self.assertEqual(reading['site_id'], 'site-closed')
        self.assertNotIn('corridor', reading)
        self.assertNotIn('closure', reading)

        payload, raw_text = self.runway('site-closed', 'delivery_advance_hours=0')
        self.assertEqual(payload['tenant_id'], self.tenant)
        self.assertEqual(payload['reading_id'], reading['id'])
        self.assertEqual(payload['measured_at'], self.measured)
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(payload['runway']['hours_to_empty'], 44.05)
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery',
                         payload['runway'])
        self.assertFalse(payload['runway']['assumptions']
                         ['confirmed_delivery_counted'])
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'], 32.14)
        self.assertEqual(option(payload, 'do_nothing')['hours_to_reserve'], 32.14)

        bring = option(payload, 'bring_delivery_forward')
        self.assertTrue(bring['available'])
        self.assertFalse(bring['delivery_effect_applied'])
        self.assertEqual(bring['hours_to_reserve'], 32.14)
        self.assertEqual(bring['hours_gained'], 0.0)
        self.assertEqual(bring['modelled_arrival_hours'], 40.0)
        self.assertEqual(bring['latest_safe_arrival_hours'], 26.14)
        self.assertFalse(bring['latest_safe_arrival_already_passed'])
        self.assertIn('arrival at 40 h is at/after the 32.1 h reserve breach',
                      bring['summary'])
        self.assertTrue(any('operator risk buffer; not a transport guarantee' in item
                            for item in bring['assumptions']))
        self.assertTrue(any('input flag, not independently verified' in item
                            for item in bring['assumptions']))
        self.assertTrue(any('Confirm the earlier arrival time and quantity' in item
                            for item in bring['data_still_needed']))
        self.assert_closure_timing_honesty(bring)
        combined = option(payload, 'combined_delivery_and_burn_reduction')
        self.assertIn(CLOSURE_ASSUMPTION, combined['assumptions'])
        self.assertIn(CLOSURE_NEEDED, combined['data_still_needed'])

        # No legacy closure score/status leaks into the pilot response or is
        # claimed as a verified corridor/route state.
        for marker in ('rail_status', 'CRITICAL', 'Synthetic closed corridor',
                       'synthetic-rail', 'closure_forecast'):
            self.assertNotIn(marker, raw_text)
        lowered = json.dumps(payload).lower()
        for false_claim in ('corridor is open', 'route is open',
                            'closure resolved', 'corridor open', 'route cleared'):
            self.assertNotIn(false_claim, lowered)
        # Pilot read/write did not mutate the separate legacy closure result.
        self.assertEqual(engine.score(legacy_config, legacy_feeds, self.now), legacy)

    def test_confirmed_delivery_clamped_cap_extends_once_and_flags_closure_timing(self):
        # Scheduled measured+10h; advance=25h clamps arrival to measured_at.
        # Delivery 1,000,000 L is capped by tank headroom 315,000 L at arrival 0
        # (and by 357,000 L at scheduled +10h for the baseline extension).
        delivery = (self.measured_dt + timedelta(hours=10)).isoformat()
        reading = self.add_reading(self.reading_body(
            'site-clamped', delivery_at=delivery, delivery_l=1000000,
            confirmed=True))
        self.assertEqual(reading['tank_capacity_l'], 500000.0)
        payload, raw_text = self.runway(
            'site-clamped', 'delivery_advance_hours=25&burn_reduction_pct=20')
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(
            payload['runway']['hours_to_reserve_with_confirmed_delivery'], 117.14)
        self.assertTrue(payload['runway']['assumptions']
                        ['confirmed_delivery_counted'])
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'], 32.14)

        bring = option(payload, 'bring_delivery_forward')
        self.assertTrue(bring['available'])
        self.assertTrue(bring['delivery_effect_applied'])
        self.assertTrue(bring['delivery_confirmed'])
        self.assertFalse(bring['conditional_on_unconfirmed_delivery'])
        self.assertEqual(bring['modelled_arrival_hours'], 0.0)
        self.assertEqual(
            datetime.fromisoformat(bring['modelled_arrival_at'].replace('Z', '+00:00')),
            self.measured_dt)
        self.assertEqual(bring['delivery_litres'], 1000000.0)
        # Clamped at measurement + tank cap: 0 + (500000-50000)/4200 = 107.14 h,
        # counted once (not double delivery / not scheduled-arrival 117.14 h).
        self.assertEqual(bring['hours_to_reserve'], 107.14)
        self.assertEqual(bring['hours_gained'], 75.0)
        self.assertNotEqual(bring['hours_to_reserve'], 117.14)
        self.assertEqual(
            bring['hours_to_reserve'],
            round((500000 - 50000) / 4200, 2))
        self.assertIn('reserve breach 107.1 h (+75.0 h)', bring['summary'])
        self.assertIn('latest safe arrival 26.1 h', bring['summary'])
        self.assertTrue(any(
            'clamped to measured_at because a delivery cannot arrive before measurement' in item
            for item in bring['assumptions']))
        self.assertTrue(any('capacity-capped at arrival' in item
                            for item in bring['assumptions']))
        self.assert_closure_timing_honesty(bring)
        self.assertIn('cost/feasibility not modelled — operator to confirm',
                      bring['data_still_needed'])

        combined = option(payload, 'combined_delivery_and_burn_reduction')
        self.assertEqual(combined['modelled_arrival_hours'], 0.0)
        self.assertTrue(combined['delivery_effect_applied'])
        self.assertEqual(combined['hours_to_reserve'], 133.93)
        self.assertEqual(combined['hours_gained'], 101.79)
        self.assertIn('Delivery arrives 0 h after measured_at with quantity 1000000 L, capacity-capped',
                      combined['assumptions'])
        self.assert_closure_timing_honesty(combined)
        for marker in ('NaN', 'Infinity', 'Error', 'Traceback'):
            self.assertNotIn(marker, raw_text)

        # Explicitly keep the reading as latest; do not add extra rows here.
        status, listing, _headers, _raw = self.request(
            '/api/pilot/readings?site_id=site-clamped', cookie=self.cookie)
        self.assertEqual(status, 200, listing)
        self.assertEqual(listing['count'], 1)
        self.assertEqual(listing['items'][0]['id'], reading['id'])

    def test_unconfirmed_never_extends_and_near_reserve_latest_safe_flagged(self):
        # Unconfirmed delivery at scheduled +10h, clamped to measurement via
        # advance=25h: baseline runway never extends and options stay explicit.
        delivery = (self.measured_dt + timedelta(hours=10)).isoformat()
        unconfirmed = self.add_reading(self.reading_body(
            'site-unconfirmed', delivery_at=delivery, delivery_l=120000,
            confirmed=False))
        payload, raw_text = self.runway(
            'site-unconfirmed', 'delivery_advance_hours=25')
        self.assertEqual(payload['reading_id'], unconfirmed['id'])
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery',
                         payload['runway'])
        self.assertFalse(payload['runway']['assumptions']
                         ['confirmed_delivery_counted'])
        self.assertNotIn('confirmed_delivery_counted": true',
                         raw_text.lower().replace(' ', ''))
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'], 32.14)
        bring = option(payload, 'bring_delivery_forward')
        self.assertTrue(bring['available'])
        self.assertFalse(bring['delivery_confirmed'])
        self.assertTrue(bring['conditional_on_unconfirmed_delivery'])
        self.assertEqual(bring['modelled_arrival_hours'], 0.0)
        self.assertEqual(bring['hours_to_reserve'], 60.71)
        self.assertEqual(bring['hours_gained'], 28.57)
        self.assertIn('(unconfirmed delivery, conditional)', bring['summary'])
        self.assertTrue(any('Delivery flagged UNCONFIRMED' in item
                            for item in bring['assumptions']))
        self.assertTrue(any('Confirm the unconfirmed delivery will actually arrive' in item
                            for item in bring['data_still_needed']))
        self.assertTrue(any('Re-save the reading with delivery_confirmed=yes' in item
                            for item in bring['data_still_needed']))
        self.assert_closure_timing_honesty(bring)
        combined = option(payload, 'combined_delivery_and_burn_reduction')
        self.assertFalse(combined['delivery_confirmed'])
        self.assertTrue(combined['conditional_on_unconfirmed_delivery'])
        self.assert_closure_timing_honesty(combined)

        # Near-reserve confirmed delivery before reserve: latest safe arrival
        # (baseline 3.0h - 6h buffer = -3.0h) already passed at measurement;
        # options must flag this honestly while runway extends once.
        delivery_2h = (self.measured_dt + timedelta(hours=2)).isoformat()
        near = self.add_reading(self.reading_body(
            'site-near-reserve', delivery_at=delivery_2h, delivery_l=30000,
            confirmed=True, level=62600))
        near_payload, near_raw = self.runway(
            'site-near-reserve', 'delivery_advance_hours=0')
        self.assertEqual(near_payload['reading_id'], near['id'])
        self.assertEqual(near_payload['runway']['hours_to_reserve'], 3.0)
        self.assertEqual(
            near_payload['runway']['hours_to_reserve_with_confirmed_delivery'],
            10.14)
        near_bring = option(near_payload, 'bring_delivery_forward')
        self.assertTrue(near_bring['available'])
        self.assertEqual(near_bring['modelled_arrival_hours'], 2.0)
        self.assertEqual(near_bring['hours_to_reserve'], 10.14)
        self.assertEqual(near_bring['hours_gained'], 7.14)
        self.assertEqual(near_bring['latest_safe_arrival_hours'], -3.0)
        self.assertTrue(near_bring['latest_safe_arrival_already_passed'])
        self.assertEqual(
            datetime.fromisoformat(
                near_bring['latest_safe_arrival_at'].replace('Z', '+00:00')),
            self.measured_dt - timedelta(hours=3))
        self.assertIn('latest safe arrival -3.0 h', near_bring['summary'])
        self.assert_closure_timing_honesty(near_bring)
        for marker in ('all-clear', 'guaranteed supply', 'closure resolved',
                       'corridor is open'):
            self.assertNotIn(marker, near_raw.lower())


if __name__ == '__main__':
    unittest.main()
