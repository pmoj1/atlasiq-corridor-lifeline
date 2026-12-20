"""A168 focused proof: pilot delivery recording duplicate/idempotency honesty.

Audit summary (existing coverage cited, not duplicated):
- Delivery fields are part of each reading snapshot; validation requires paired
  `next_delivery_at`/`next_delivery_l`, nonnegative finite quantity, valid
  timezone timestamp not before `measured_at`, and valid confirmed flag
  (`corridor_lifeline/fuel_ingestion.py:126-153`); runway counts a confirmed
  future delivery once before reserve with capacity cap
  (`fuel_ingestion.py:246-295`); options bring-forward/combined use the same
  single-reading delivery policy (`corridor_lifeline/pilot_options.py:183-194,
  339-430,565-643`).
- Existing A94 tests prove confirmed future delivery exact timing/cap,
  unconfirmed/pending not counted, other tenant/site delivery read isolation,
  and past/at-measurement/after-breach no double-count
  (`tests/test_pilot_delivery_runway.py:129-333`). Pure validation/runway
  delivery edges are in `tests/test_ingestion_runway_integrity.py:78-190` and
  unknown/partial delivery degradation in
  `tests/test_pilot_runway_unknown_data.py:153-227`. General ingestion
  duplicate/idempotency and bulk atomicity are covered by A122/A155/A162
  (`tests/test_pilot_ingestion_idempotency.py:146-330`,
  `tests/test_csv_reimport_idempotency.py:58-290`,
  `tests/test_pilot_bulk_import_atomicity.py:148-392`); HTTP past-delivery
  rejection is in `tests/test_pilot_delivery_runway.py:259-285`.

Uncovered delivery-specific gaps covered here only, temp SQLite/loopback:
- recording the same confirmed-delivery reading twice manually stores two
  honest history rows but runway/options count the delivery once (not doubled);
  exact CSV re-import of that manual delivery row skips referencing the manual
  id and adds no reading/audit import/double-count;
- a cross-tenant delivery write attempt via spoofed body tenant/actor writes
  only the session tenant; same-named and other-tenant-only delivery reads stay
  isolated with own IDs/extensions and foreign read is generic 404 without
  delivery data/tenant leakage;
- invalid delivery quantities/timestamps/flags (negative, nonnumeric, nonfinite,
  bad/naive/before timestamp, missing paired field, invalid confirmed flag)
  are rejected cleanly on manual and CSV paths with exact bounded errors, zero
  partial rows, no stack/secret/site/other-tenant echo/audit leakage.

Synthetic/local only; no production changes, secrets, deployment, provider
calls, package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService

TOKEN = 'd' * 32
PASSWORD_A = 'correct-horse-A168-a'
PASSWORD_B = 'correct-horse-A168-b'
EMAIL_A = 'synthetic-a168-a@example.invalid'
EMAIL_B = 'synthetic-a168-b@example.invalid'
HEADER = ','.join(TEMPLATE_HEADER)


def option(payload, option_id):
    for entry in payload['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id!r} missing')


class PilotDeliveryIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.measured = (self.now - timedelta(hours=1)).isoformat()
        self.delivery_10h = (self.now + timedelta(hours=9)).isoformat()
        self.tenant_a = self.service.auth.create_tenant('Synthetic A168 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A168 Tenant B')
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
            headers['Content-Type'] = content_type or 'text/csv; charset=utf-8'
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
            '/api/pilot/login', body={'email': email, 'password': password},
            cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def reading_body(self, site_id='site-shared', measured_at=None, *,
                     delivery_at=None, delivery_l=None, confirmed=True,
                     level=185000, capacity=500000, burn=4200, reserve=50000):
        body = {
            'site_id': site_id,
            'measured_at': measured_at or self.measured,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }
        if delivery_at is not None:
            body['next_delivery_at'] = delivery_at
        if delivery_l is not None:
            body['next_delivery_l'] = delivery_l
        if delivery_at is not None or delivery_l is not None:
            body['delivery_confirmed'] = confirmed
        return body

    def add_reading(self, cookie, body):
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=cookie, body=body)
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def runway(self, cookie, site_id, query=''):
        suffix = ('?' + query) if query else ''
        return self.request(f'/api/pilot/sites/{site_id}/runway{suffix}',
                            cookie=cookie)

    def post_csv(self, cookie, text):
        return self.request('/api/pilot/readings/import', cookie=cookie,
                            raw=text.encode('utf-8'), content_type='text/csv')

    @staticmethod
    def csv_row(site_id, measured_at, *, next_at='', next_l='', confirmed=''):
        return ','.join(str(value) for value in (
            site_id, measured_at, 500000, 185000, 4200, 50000,
            next_at, next_l, confirmed))

    def test_recording_same_confirmed_delivery_twice_does_not_double_count_runway(self):
        body = self.reading_body(
            delivery_at=self.delivery_10h, delivery_l=120000, confirmed=True)
        first = self.add_reading(self.cookie_a, body)
        second = self.add_reading(self.cookie_a, body)
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual({first['tenant_id'], second['tenant_id']},
                         {self.tenant_a})
        self.assertEqual(first['source'], 'manual')
        self.assertEqual(second['source'], 'manual')
        self.assertEqual(first['next_delivery_at'], self.delivery_10h)
        self.assertEqual(second['next_delivery_at'], self.delivery_10h)
        self.assertEqual(first['next_delivery_l'], 120000.0)
        self.assertEqual(second['next_delivery_l'], 120000.0)
        self.assertTrue(first['delivery_confirmed'])
        self.assertTrue(second['delivery_confirmed'])

        # Two honest manual history rows exist, but runway/options use one
        # latest reading snapshot: delivery is counted once (60.71 h), never
        # doubled (e.g. not 87.38 h / not two stacked 120000 L deliveries).
        status, payload, headers, _raw = self.runway(
            self.cookie_a, 'site-shared')
        self.assertEqual(status, 200, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(payload['tenant_id'], self.tenant_a)
        self.assertEqual(payload['reading_id'], second['id'])
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(
            payload['runway']['hours_to_reserve_with_confirmed_delivery'], 60.71)
        self.assertTrue(payload['runway']['assumptions']
                        ['confirmed_delivery_counted'])
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'],
                         32.14)
        bring = option(payload, 'bring_delivery_forward')
        self.assertTrue(bring['available'])
        self.assertTrue(bring['delivery_confirmed'])
        self.assertFalse(bring['conditional_on_unconfirmed_delivery'])
        self.assertEqual(bring['delivery_litres'], 120000.0)
        self.assertEqual(bring['hours_to_reserve'], 60.71)
        self.assertEqual(bring['hours_gained'], 28.57)
        doubled = round(10 + (185000 - 4200 * 10 + 240000 - 50000) / 4200, 2)
        self.assertNotEqual(
            payload['runway']['hours_to_reserve_with_confirmed_delivery'],
            doubled)
        listing = self.request('/api/pilot/readings?site_id=site-shared',
                               cookie=self.cookie_a)[1]
        self.assertEqual(listing['count'], 2)
        self.assertEqual({item['id'] for item in listing['items']},
                         {first['id'], second['id']})

        # Exact CSV re-import of the same manual delivery row skips as a
        # duplicate referencing the oldest manual row id; no new row/import
        # audit and no double-count.
        csv_text = HEADER + '\n' + self.csv_row(
            'site-shared', self.measured, next_at=self.delivery_10h,
            next_l='120000', confirmed='yes') + '\n'
        status, imported, headers, raw = self.post_csv(self.cookie_a, csv_text)
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported['imported'], 0)
        self.assertEqual(imported['sites'], [])
        self.assertEqual(imported['readings'], [])
        self.assertEqual(imported['row_errors'], [])
        self.assertEqual(imported['duplicates'], [{
            'row': 2, 'site_id': 'site-shared',
            'measured_at': self.measured,
            'existing_reading_id': first['id'],
        }])
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertNotIn(EMAIL_B, raw.decode('utf-8'))
        self.assertEqual(self.request(
            '/api/pilot/readings?site_id=site-shared',
            cookie=self.cookie_a)[1], listing)
        status, after, _headers, _raw = self.runway(
            self.cookie_a, 'site-shared')
        self.assertEqual(status, 200, after)
        self.assertEqual(
            {k: v for k, v in after.items() if k != 'as_of'},
            {k: v for k, v in payload.items() if k != 'as_of'})
        self.assertEqual(
            after['runway']['hours_to_reserve_with_confirmed_delivery'], 60.71)
        audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual([item['action'] for item in audit],
                         ['csv_import_duplicates_skipped',
                          'reading_manual', 'reading_manual'])
        self.assertEqual(audit[0]['detail']['imported'], 0)
        self.assertEqual(audit[0]['detail']['duplicates'], 1)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_cross_tenant_delivery_write_spoof_and_read_isolation(self):
        b_shared = self.add_reading(self.cookie_b, self.reading_body(
            'site-shared', delivery_at=self.delivery_10h,
            delivery_l=120000, confirmed=True))
        b_only = self.add_reading(self.cookie_b, self.reading_body(
            'site-b-only', delivery_at=self.delivery_10h,
            delivery_l=120000, confirmed=True))
        b_before_readings = self.service.pilot_store.export_readings(self.tenant_b)
        b_before_audit = self.service.pilot_store.list_audit(self.tenant_b, limit=500)
        status, b_before, _headers, _raw = self.runway(
            self.cookie_b, 'site-shared')
        self.assertEqual(status, 200, b_before)
        self.assertEqual(
            b_before['runway']['hours_to_reserve_with_confirmed_delivery'], 60.71)
        self.assertEqual(b_before['reading_id'], b_shared['id'])

        # Tenant A supplies spoofed tenant_id/actor from B in a confirmed-
        # delivery manual write; only tenant A gets the row, with its own
        # delivery timing/quantity/extension (5 h arrival, 80000 L -> 51.19 h).
        a_delivery = (self.now + timedelta(hours=4)).isoformat()
        body = self.reading_body(
            'site-shared', delivery_at=a_delivery, delivery_l=80000,
            confirmed=True)
        body.update({'tenant_id': self.tenant_b, 'actor': EMAIL_B,
                     'source': 'csv_import'})
        status, created_a, headers, raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a, body=body)
        self.assertEqual(status, 201, created_a)
        self.assertIsNone(headers.get('Set-Cookie'))
        a_reading = created_a['reading']
        self.assertEqual(a_reading['tenant_id'], self.tenant_a)
        self.assertEqual(a_reading['actor'], EMAIL_A)
        self.assertEqual(a_reading['source'], 'manual')
        self.assertEqual(a_reading['next_delivery_at'], a_delivery)
        self.assertEqual(a_reading['next_delivery_l'], 80000.0)
        self.assertTrue(a_reading['delivery_confirmed'])
        created_text = json.dumps(created_a) + raw.decode('utf-8')
        for marker in (EMAIL_B, self.tenant_b, b_shared['id'], b_only['id'],
                       'site-b-only', 'Traceback', 'sqlite', 'File "', '<'):
            self.assertNotIn(marker, created_text)

        status, a_runway, _headers, _raw = self.runway(
            self.cookie_a, 'site-shared')
        self.assertEqual(status, 200, a_runway)
        self.assertEqual(a_runway['tenant_id'], self.tenant_a)
        self.assertEqual(a_runway['reading_id'], a_reading['id'])
        self.assertEqual(
            a_runway['runway']['hours_to_reserve_with_confirmed_delivery'], 51.19)
        self.assertTrue(a_runway['runway']['assumptions']
                        ['confirmed_delivery_counted'])
        self.assertEqual(option(a_runway, 'bring_delivery_forward')
                         ['delivery_litres'], 80000.0)
        # B's delivery data/read/export/audit remain unchanged; A cannot read
        # B's same-named or B-only delivery rows, and foreign read is generic.
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         b_before_readings)
        self.assertEqual(self.service.pilot_store.list_audit(self.tenant_b, limit=500),
                         b_before_audit)
        status, b_after, _headers, _raw = self.runway(
            self.cookie_b, 'site-shared')
        self.assertEqual(status, 200, b_after)
        self.assertEqual(b_after['reading_id'], b_shared['id'])
        self.assertEqual(
            b_after['runway']['hours_to_reserve_with_confirmed_delivery'], 60.71)
        self.assertEqual(option(b_after, 'bring_delivery_forward')
                         ['delivery_litres'], 120000.0)
        status, b_only_a, _headers, _raw = self.runway(
            self.cookie_a, 'site-b-only')
        self.assertEqual(status, 404)
        self.assertEqual({k: v for k, v in b_only_a.items() if k != 'request_id'},
                         {'error': 'No ingested readings for this site'})
        self.assertNotIn('runway', b_only_a)
        self.assertNotIn('headline', b_only_a)
        status, missing_a, _headers, _raw = self.runway(
            self.cookie_a, 'never-existed-a')
        self.assertEqual(status, 404)
        self.assertEqual({k: v for k, v in b_only_a.items() if k != 'request_id'},
                         {k: v for k, v in missing_a.items() if k != 'request_id'})
        status, foreign_read, _headers, _raw = self.request(
            f"/api/pilot/readings/{b_shared['id']}", cookie=self.cookie_a)
        self.assertEqual(status, 404)
        self.assertEqual({k: v for k, v in foreign_read.items()
                          if k != 'request_id'}, {'error': 'Reading not found'})
        self.assertNotIn(b_shared['id'], json.dumps(b_only_a))
        self.assertNotIn(b_shared['id'], json.dumps(foreign_read))
        a_audit_blob = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_a, limit=500))
        b_audit_blob = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_b, limit=500))
        for marker in (EMAIL_B, self.tenant_b, b_shared['id'], b_only['id']):
            self.assertNotIn(marker, json.dumps(a_runway))
            self.assertNotIn(marker, a_audit_blob)
        for marker in (EMAIL_A, self.tenant_a, a_reading['id']):
            self.assertNotIn(marker, json.dumps(b_after))
            self.assertNotIn(marker, b_audit_blob)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_invalid_delivery_quantities_and_timestamps_rejected_cleanly_no_leak(self):
        secret_b = self.add_reading(self.cookie_b, self.reading_body(
            'secret-b-delivery-site', delivery_at=self.delivery_10h,
            delivery_l=120000, confirmed=True))
        b_before = self.service.pilot_store.export_readings(self.tenant_b)
        b_audit_before = self.service.pilot_store.list_audit(self.tenant_b, limit=500)
        before = (datetime.fromisoformat(self.measured)
                  - timedelta(hours=1)).isoformat()
        base = self.reading_body('site-invalid-delivery')
        cases = [
            ('negative_quantity',
             {'next_delivery_at': self.delivery_10h,
              'next_delivery_l': -1, 'delivery_confirmed': True},
             ['next_delivery_l must be zero or more']),
            ('nonnumeric_quantity',
             {'next_delivery_at': self.delivery_10h,
              'next_delivery_l': 'secret-qty-marker',
              'delivery_confirmed': True},
             ['next_delivery_l must be a number']),
            ('nonfinite_nan_quantity',
             {'next_delivery_at': self.delivery_10h,
              'next_delivery_l': 'nan', 'delivery_confirmed': True},
             ['next_delivery_l must be zero or more']),
            ('nonfinite_inf_quantity',
             {'next_delivery_at': self.delivery_10h,
              'next_delivery_l': 'inf', 'delivery_confirmed': True},
             ['next_delivery_l must be zero or more']),
            ('bad_timestamp',
             {'next_delivery_at': 'secret-ts-marker',
              'next_delivery_l': 120000, 'delivery_confirmed': True},
             ['next_delivery_at is not a valid ISO timestamp']),
            ('naive_timestamp',
             {'next_delivery_at': '2026-12-18T10:00:00',
              'next_delivery_l': 120000, 'delivery_confirmed': True},
             ['next_delivery_at must include a timezone (e.g. +08:00 for Perth)']),
            ('before_measured_at',
             {'next_delivery_at': before,
              'next_delivery_l': 120000, 'delivery_confirmed': True},
             ['next_delivery_at is before measured_at']),
            ('missing_quantity',
             {'next_delivery_at': self.delivery_10h,
              'delivery_confirmed': True},
             ['next_delivery_at and next_delivery_l must be given together']),
            ('missing_timestamp',
             {'next_delivery_l': 120000, 'delivery_confirmed': True},
             ['next_delivery_at and next_delivery_l must be given together']),
            ('invalid_confirmed_flag',
             {'next_delivery_at': self.delivery_10h,
              'next_delivery_l': 120000, 'delivery_confirmed': 'maybe'},
             ['delivery_confirmed must be yes or no']),
        ]
        before_audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        for label, overrides, expected_errors in cases:
            with self.subTest(case=label):
                status, payload, headers, raw = self.request(
                    '/api/pilot/readings', cookie=self.cookie_a,
                    body={**base, **overrides})
                self.assertEqual(status, 422, payload)
                self.assertEqual(set(payload),
                                 {'error', 'errors', 'request_id'})
                self.assertEqual(payload['error'], 'Reading validation failed')
                self.assertEqual(payload['errors'], expected_errors)
                self.assertEqual(payload['request_id'],
                                 headers.get('X-Request-ID'))
                self.assertIsNone(headers.get('Set-Cookie'))
                raw_text = raw.decode('utf-8')
                self.assertLess(len(raw_text), 2048)
                for marker in ('site-invalid-delivery', 'secret-qty-marker',
                               'secret-ts-marker', 'secret-b-delivery-site',
                               'site-b-only', '222000', '120000', '80000',
                               PASSWORD_A, PASSWORD_B, EMAIL_B, self.tenant_b,
                               secret_b['id'], 'Traceback', 'sqlite',
                               'File "', '<'):
                    self.assertNotIn(marker, raw_text)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        audit_after = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        new_audit = audit_after[:len(audit_after) - len(before_audit)]
        self.assertEqual(len(new_audit), len(cases))
        self.assertEqual({item['action'] for item in new_audit},
                         {'reading_rejected'})
        for item in new_audit:
            self.assertIsNone(item['entity_id'])
            self.assertLessEqual(set(item['detail']), {'reason', 'count'})
        audit_blob = json.dumps(new_audit)
        for marker in ('site-invalid-delivery', 'secret-qty-marker',
                       'secret-ts-marker', EMAIL_B, self.tenant_b,
                       secret_b['id']):
            self.assertNotIn(marker, audit_blob)

        # Delivery-invalid rows in one CSV batch are reported per row with
        # exact errors and reject atomically (valid leading row not stored).
        rows = [
            HEADER,
            self.csv_row('site-csv-valid', self.measured),
            self.csv_row('site-csv-negative', self.measured,
                         next_at=self.delivery_10h, next_l='-1', confirmed='yes'),
            self.csv_row('site-csv-bad-ts', self.measured,
                         next_at='secret-ts-marker', next_l='120000',
                         confirmed='yes'),
            self.csv_row('site-csv-missing-qty', self.measured,
                         next_at=self.delivery_10h, confirmed='yes'),
            self.csv_row('site-csv-naive-ts', self.measured,
                         next_at='2026-12-18T10:00:00', next_l='120000',
                         confirmed='yes'),
        ]
        status, rejected, headers, raw = self.post_csv(
            self.cookie_a, '\n'.join(rows) + '\n')
        self.assertEqual(status, 422, rejected)
        self.assertEqual(set(rejected),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(rejected['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(rejected['imported'], 0)
        self.assertEqual(rejected['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual([item['row'] for item in rejected['row_errors']],
                         [3, 4, 5, 6])
        self.assertEqual(
            [item['errors'] for item in rejected['row_errors']],
            [['next_delivery_l must be zero or more'],
             ['next_delivery_at is not a valid ISO timestamp'],
             ['next_delivery_at and next_delivery_l must be given together'],
             ['next_delivery_at must include a timezone (e.g. +08:00 for Perth)']])
        rejected_text = raw.decode('utf-8')
        self.assertLess(len(rejected_text), 4096)
        for marker in ('site-csv-valid', 'site-csv-negative', 'site-csv-bad-ts',
                       'site-csv-missing-qty', 'site-csv-naive-ts',
                       'secret-ts-marker', 'secret-b-delivery-site',
                       PASSWORD_A, PASSWORD_B, EMAIL_B, self.tenant_b,
                       secret_b['id'], 'Traceback', 'sqlite', 'File "', '<'):
            self.assertNotIn(marker, rejected_text)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         b_before)
        self.assertEqual(self.service.pilot_store.list_audit(self.tenant_b, limit=500),
                         b_audit_before)
        final_audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual(final_audit[0]['action'], 'csv_import_rejected')
        self.assertEqual(final_audit[0]['detail'],
                         {'reason': 'row_errors', 'count': 4})
        self.assertNotIn(self.tenant_b, json.dumps(final_audit[:1]))
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()
