"""A94 focused proof: pilot delivery effects on runway and options.

Existing pure/options tests cover unit arithmetic and individual edges. This
file covers the previously unasserted HTTP integration boundaries:
- confirmed future delivery extends runway with exact timing/magnitude and is
  marked in options as confirmed (not conditional), including capacity cap;
- unconfirmed/pending delivery never silently extends runway; options are
  explicitly conditional or unavailable with data still needed;
- a delivery in another tenant or another site of the same tenant never
  affects this site's runway/headline/options;
- delivery before measurement is rejected (manual + CSV), delivery exactly at
  measurement is counted exactly once (no double count), and a delivery after
  the reserve breach does not extend baseline runway.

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

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

TOKEN = 'u' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'
EMAIL_A = 'synthetic-a94-a@example.invalid'
EMAIL_B = 'synthetic-a94-b@example.invalid'


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotDeliveryRunwayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc)
        self.measured = (self.now - timedelta(hours=1)).isoformat()
        self.delivery_10h = (self.now + timedelta(hours=9)).isoformat()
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

    def request(self, path, *, body=None, raw=None, cookie='', content_type=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            headers['Content-Type'] = content_type or 'text/csv; charset=utf-8'
        elif body is not None:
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

    def reading_body(self, site_id='site-a', *, delivery_at=None,
                     delivery_l=None, confirmed=False, **overrides):
        body = {
            'site_id': site_id,
            'measured_at': self.measured,
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        if delivery_at is not None:
            body['next_delivery_at'] = delivery_at
            body['next_delivery_l'] = delivery_l
            body['delivery_confirmed'] = confirmed
        body.update(overrides)
        return body

    def add_reading(self, cookie, body):
        status, payload, _headers = self.request(
            '/api/pilot/readings', body=body, cookie=cookie)
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def runway(self, cookie, site_id, query=''):
        suffix = ('?' + query) if query else ''
        return self.request(f'/api/pilot/sites/{site_id}/runway{suffix}', cookie=cookie)

    def assert_no_confirmed_extension(self, payload):
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery', payload['runway'])
        self.assertFalse(payload['runway']['assumptions']['confirmed_delivery_counted'])
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)

    def test_confirmed_future_delivery_extends_with_exact_timing_and_magnitude(self):
        reading = self.add_reading(self.cookie_a, self.reading_body(
            site_id='site-confirmed', delivery_at=self.delivery_10h,
            delivery_l=120000, confirmed=True))
        status, payload, headers = self.runway(
            self.cookie_a, 'site-confirmed', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(payload['reading_id'], reading['id'])
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(payload['runway']['hours_to_empty'], 44.05)
        # +10 h arrival: 185000 - 4200*10 = 143000 L, +120000 L = 263000 L,
        # then (263000 - 50000) / 4200 = 50.714 h -> 60.71 h from measurement.
        self.assertEqual(
            payload['runway']['hours_to_reserve_with_confirmed_delivery'], 60.71)
        self.assertTrue(payload['runway']['assumptions']['confirmed_delivery_counted'])
        bring = option(payload, 'bring_delivery_forward')
        self.assertTrue(bring['available'])
        self.assertTrue(bring['delivery_confirmed'])
        self.assertFalse(bring['conditional_on_unconfirmed_delivery'])
        self.assertTrue(bring['delivery_effect_applied'])
        self.assertEqual(bring['modelled_arrival_hours'], 10.0)
        self.assertEqual(bring['delivery_litres'], 120000.0)
        self.assertEqual(bring['hours_to_reserve'], 60.71)
        self.assertEqual(bring['hours_gained'], 28.57)
        self.assertIn('reserve breach 60.7 h (+28.6 h)', bring['summary'])
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'], 32.14)
        self.assertIn('32.1 hours of fuel left before reserve', payload['headline'])
        self.assertIn('Options: ', payload['headline'])

        # Capacity cap: full tank at delivery -> 10 + (500000-50000)/4200 = 117.14 h.
        self.add_reading(self.cookie_a, self.reading_body(
            site_id='site-capped', delivery_at=self.delivery_10h,
            delivery_l=1000000, confirmed=True))
        status, capped, _ = self.runway(
            self.cookie_a, 'site-capped', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, capped)
        self.assertEqual(
            capped['runway']['hours_to_reserve_with_confirmed_delivery'], 117.14)
        self.assertEqual(capped['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(option(capped, 'bring_delivery_forward')['hours_to_reserve'],
                         117.14)

    def test_unconfirmed_and_pending_deliveries_never_silently_extend_runway(self):
        # Unconfirmed delivery: baseline runway unchanged, no confirmed extension key.
        self.add_reading(self.cookie_a, self.reading_body(
            site_id='site-unconfirmed', delivery_at=self.delivery_10h,
            delivery_l=120000, confirmed=False))
        status, payload, _ = self.runway(
            self.cookie_a, 'site-unconfirmed', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, payload)
        self.assert_no_confirmed_extension(payload)
        bring = option(payload, 'bring_delivery_forward')
        self.assertTrue(bring['available'])
        self.assertFalse(bring['delivery_confirmed'])
        self.assertTrue(bring['conditional_on_unconfirmed_delivery'])
        self.assertEqual(bring['hours_to_reserve'], 60.71)
        self.assertEqual(bring['hours_gained'], 28.57)
        self.assertIn('(unconfirmed delivery, conditional)', bring['summary'])
        self.assertTrue(any('Confirm the unconfirmed delivery' in text
                            for text in bring['data_still_needed']))
        self.assertTrue(any('unconfirmed' in text.lower()
                            for text in payload['headline'].split('Options: ', 1)[1:][0]
                            .split('; ')))
        combined = option(payload, 'combined_delivery_and_burn_reduction')
        self.assertTrue(combined['conditional_on_unconfirmed_delivery'])
        self.assertFalse(combined['delivery_confirmed'])

        # Pending/unspecified delivery fields: no extension and option unavailable.
        self.add_reading(self.cookie_a, self.reading_body(site_id='site-pending'))
        status, pending, _ = self.runway(
            self.cookie_a, 'site-pending', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, pending)
        self.assert_no_confirmed_extension(pending)
        missing = option(pending, 'bring_delivery_forward')
        self.assertFalse(missing['available'])
        self.assertEqual(missing['status'], 'unavailable_missing_delivery')
        self.assertIsNone(missing['hours_to_reserve'])
        self.assertIsNone(missing['hours_gained'])
        self.assertIsNone(missing['new_reserve_breach_at'])
        self.assertTrue(any('Add next_delivery_at' in text
                            for text in missing['data_still_needed']))
        self.assertFalse(option(pending, 'combined_delivery_and_burn_reduction')
                         ['available'])

    def test_delivery_other_tenant_or_other_site_never_affects_this_site(self):
        # Tenant B same site id has a confirmed extension; tenant A same site id has none.
        self.add_reading(self.cookie_b, self.reading_body(
            site_id='site-shared', delivery_at=self.delivery_10h,
            delivery_l=120000, confirmed=True))
        self.add_reading(self.cookie_a, self.reading_body(site_id='site-shared'))
        status, a_shared, _ = self.runway(
            self.cookie_a, 'site-shared', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, a_shared)
        self.assertEqual(a_shared['tenant_id'], self.tenant_a)
        self.assert_no_confirmed_extension(a_shared)
        self.assertFalse(option(a_shared, 'bring_delivery_forward')['available'])
        status, b_shared, _ = self.runway(
            self.cookie_b, 'site-shared', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, b_shared)
        self.assertEqual(b_shared['tenant_id'], self.tenant_b)
        self.assertEqual(
            b_shared['runway']['hours_to_reserve_with_confirmed_delivery'], 60.71)

        # Same tenant: a confirmed delivery on site-b does not affect site-a.
        self.add_reading(self.cookie_a, self.reading_body(site_id='site-a'))
        self.add_reading(self.cookie_a, self.reading_body(
            site_id='site-b', delivery_at=self.delivery_10h,
            delivery_l=120000, confirmed=True))
        status, a_site, _ = self.runway(
            self.cookie_a, 'site-a', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, a_site)
        self.assert_no_confirmed_extension(a_site)
        self.assertFalse(option(a_site, 'bring_delivery_forward')['available'])
        self.assertIn('not modelled — next delivery time/quantity not supplied',
                      option(a_site, 'bring_delivery_forward')['summary'])
        status, b_site, _ = self.runway(
            self.cookie_a, 'site-b', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, b_site)
        self.assertEqual(
            b_site['runway']['hours_to_reserve_with_confirmed_delivery'], 60.71)
        self.assertEqual(option(b_site, 'bring_delivery_forward')['hours_gained'],
                         28.57)
        # Re-check site-a after site-b: still baseline and unchanged headline.
        status, a_again, _ = self.runway(
            self.cookie_a, 'site-a', 'delivery_advance_hours=0')
        self.assertEqual(status, 200)
        self.assertEqual({k: v for k, v in a_again.items() if k != 'as_of'},
                         {k: v for k, v in a_site.items() if k != 'as_of'})

    def test_past_late_and_at_measurement_deliveries_do_not_double_count(self):
        # Delivery before measured_at is rejected (manual and CSV atomic), no row stored.
        before = (datetime.fromisoformat(self.measured)
                  - timedelta(hours=1)).isoformat()
        status, rejected, _ = self.request(
            '/api/pilot/readings', cookie=self.cookie_a, body={
                **self.reading_body(site_id='site-past', delivery_at=before,
                                    delivery_l=120000, confirmed=True)})
        self.assertEqual(status, 422, rejected)
        self.assertEqual(rejected['error'], 'Reading validation failed')
        self.assertIn('next_delivery_at is before measured_at',
                      json.dumps(rejected['errors']))
        csv_text = (','.join(fuel_ingestion.TEMPLATE_HEADER) + '\n'
                    f'site-past-csv,{self.measured},500000,185000,4200,50000,'
                    f'{before},120000,yes\n')
        status, import_error, _ = self.request(
            '/api/pilot/readings/import', raw=csv_text.encode('utf-8'),
            cookie=self.cookie_a)
        self.assertEqual(status, 422, import_error)
        self.assertEqual(import_error['imported'], 0)
        self.assertIn('next_delivery_at is before measured_at',
                      json.dumps(import_error['row_errors']))
        status, sites, _ = self.request('/api/pilot/sites', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertNotIn('site-past', {item['site_id'] for item in sites['items']})
        self.assertNotIn('site-past-csv', {item['site_id'] for item in sites['items']})

        # Delivery exactly at measured_at: counted once, not twice.
        # 185000 + 120000 = 305000 L -> (305000 - 50000)/4200 = 60.71 h.
        self.add_reading(self.cookie_a, self.reading_body(
            site_id='site-at-measure', delivery_at=self.measured,
            delivery_l=120000, confirmed=True))
        status, at_measure, _ = self.runway(
            self.cookie_a, 'site-at-measure', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, at_measure)
        self.assertEqual(
            at_measure['runway']['hours_to_reserve_with_confirmed_delivery'], 60.71)
        self.assertNotEqual(
            at_measure['runway']['hours_to_reserve_with_confirmed_delivery'],
            round((185000 + 240000 - 50000) / 4200, 2),
            'delivery must be counted once, not double-counted')
        bring = option(at_measure, 'bring_delivery_forward')
        self.assertEqual(bring['modelled_arrival_hours'], 0.0)
        self.assertEqual(bring['hours_gained'], 28.57)

        # Delivery after the reserve breach (+40 h): not counted in baseline runway;
        # only an explicit bring-forward option (arrival before breach) can use it.
        late = (self.now + timedelta(hours=39)).isoformat()  # measured +40 h
        self.add_reading(self.cookie_a, self.reading_body(
            site_id='site-late', delivery_at=late,
            delivery_l=120000, confirmed=True))
        status, late_zero, _ = self.runway(
            self.cookie_a, 'site-late', 'delivery_advance_hours=0')
        self.assertEqual(status, 200, late_zero)
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery',
                         late_zero['runway'])
        self.assertEqual(late_zero['runway']['hours_to_reserve'], 32.14)
        self.assertFalse(late_zero['runway']['assumptions']['confirmed_delivery_counted'])
        late_bring = option(late_zero, 'bring_delivery_forward')
        self.assertTrue(late_bring['available'])
        self.assertFalse(late_bring['delivery_effect_applied'])
        self.assertEqual(late_bring['hours_gained'], 0.0)
        self.assertEqual(late_bring['hours_to_reserve'], 32.14)
        self.assertIn('reserve breach', late_bring['summary'])
        # Default bring-forward 12 h moves arrival to +28 h (before 32.1 h breach)
        # and is labelled as an option, not a silent baseline extension.
        status, late_default, _ = self.runway(self.cookie_a, 'site-late')
        self.assertEqual(status, 200, late_default)
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery',
                         late_default['runway'])
        self.assertEqual(late_default['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(option(late_default, 'do_nothing')['hours_to_reserve'], 32.14)
        self.assertEqual(option(late_default, 'bring_delivery_forward')['hours_gained'],
                         28.57)


if __name__ == '__main__':
    unittest.main()
