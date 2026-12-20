"""A122 focused proof: pilot ingestion duplicate/idempotency boundaries.

Audit summary (covered elsewhere, not duplicated here):
- Exact CSV batch re-import skipping/idempotency is already proven by A49:
  same CSV re-import, partial overlap, differing same-timestamp rows still
  importing, timezone-equivalent duplicates, cross-tenant exact-row isolation,
  reading-cap duplicates and concurrent identical imports
  (``tests/test_csv_reimport_idempotency.py:58-290``); implementation is
  tenant-scoped canonical identity + ``insert_csv_readings`` in one
  ``BEGIN IMMEDIATE`` transaction (``corridor_lifeline/pilot_data.py:68-105,
  282-385``, ``mining_server.py:694-737``, wiring policy
  ``docs/pilot-api-wiring.md:68``).
- Read-only pre-existing duplicate detection and distinct same-timestamp rows
  are covered by ``tests/test_duplicate_readings_detection.py:88-205``;
  deterministic rowid tie-break for different values at the same instant is
  covered by ``tests/test_ingestion_runway_integrity.py:393-403``; same-value
  in-file duplicate row rejection is covered by
  ``tests/test_fuel_ingestion.py:129-135`` and
  ``tests/test_ingestion_runway_integrity.py:192-202`` (HTTP/backend atomic
  rejection in ``tests/test_backend_contract.py:753-780``).

Remaining uncovered boundaries covered here only, over synthetic temp
SQLite/loopback HTTP:
- repeated manual POST of the same synthetic reading does not double-count
  fuel/runway (manual history rows are honestly reported, but runway/options
  use one latest reading, never sums);
- CSV re-import of an exact reading originally created manually is skipped,
  references the manual row, leaves runway/readings unchanged and adds no
  duplicate reading row;
- conflicting in-file duplicate (same site/timestamp, different values) is
  rejected generically and atomically with no raw value/site/tenant leak;
- cross-tenant conflicting same-site/timestamp rows are isolated; duplicate
  references point only at the caller tenant's own reading and audit/response
  bodies never contain the other tenant's id/data.

Synthetic temp SQLite/loopback only; no production changes, secrets,
deployment, provider calls, package installs or buyer contact.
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

TOKEN = 'i' * 32
PASSWORD_A = 'correct-horse-A122-a'
PASSWORD_B = 'correct-horse-A122-b'
EMAIL_A = 'synthetic-a122-a@example.invalid'
EMAIL_B = 'synthetic-a122-b@example.invalid'
HEADER = ','.join(TEMPLATE_HEADER)


class PilotIngestionIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.measured = (datetime.now(timezone.utc)
                         - timedelta(hours=1)).replace(microsecond=0).isoformat()
        self.tenant_a = self.service.auth.create_tenant('Synthetic A122 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A122 Tenant B')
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
            '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def reading_body(self, site_id, *, level=185000, capacity=500000,
                     burn=4200, reserve=50000):
        return {
            'site_id': site_id,
            'measured_at': self.measured,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }

    @staticmethod
    def csv_row(site_id, measured_at, level=185000, capacity=500000,
                burn=4200, reserve=50000):
        return ','.join(str(value) for value in (
            site_id, measured_at, capacity, level, burn, reserve,
            '', '', ''))

    def post_csv(self, rows, cookie):
        text = '\n'.join([HEADER, *rows]) + '\n'
        return self.request('/api/pilot/readings/import', cookie=cookie,
                            raw=text.encode('utf-8'), content_type='text/csv')

    def list_readings(self, cookie, site_id=None):
        suffix = f'?site_id={site_id}' if site_id else ''
        status, payload, _headers, _raw = self.request(
            f'/api/pilot/readings{suffix}', cookie=cookie)
        self.assertEqual(status, 200, payload)
        return payload

    def runway(self, cookie, site_id):
        status, payload, headers, raw = self.request(
            f'/api/pilot/sites/{site_id}/runway', cookie=cookie)
        return status, payload, headers, raw

    def test_manual_resubmit_same_reading_does_not_double_count_fuel_or_runway(self):
        body = self.reading_body('site-manual-repeat')
        status, first, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a, body=body)
        self.assertEqual(status, 201, first)
        status, second, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a, body=body)
        self.assertEqual(status, 201, second)
        first_reading = first['reading']
        second_reading = second['reading']
        # Manual POST is not deduplicated by design (A49 changed CSV only):
        # repeated manual history rows are stored honestly with distinct IDs.
        self.assertNotEqual(first_reading['id'], second_reading['id'])
        self.assertEqual(first_reading['tenant_id'], self.tenant_a)
        self.assertEqual(second_reading['tenant_id'], self.tenant_a)
        self.assertEqual({first_reading['source'], second_reading['source']},
                         {'manual'})
        self.assertEqual(first_reading['fuel_level_l'], 185000.0)
        self.assertEqual(second_reading['fuel_level_l'], 185000.0)
        self.assertEqual(first_reading['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(second_reading['runway']['hours_to_reserve'], 32.14)

        listing = self.list_readings(self.cookie_a, 'site-manual-repeat')
        self.assertEqual(listing['count'], 2)
        self.assertEqual({item['id'] for item in listing['items']},
                         {first_reading['id'], second_reading['id']})
        self.assertEqual({item['fuel_level_l'] for item in listing['items']},
                         {185000.0})
        sites = self.request('/api/pilot/sites', cookie=self.cookie_a)[1]
        self.assertEqual([(item['site_id'], item['reading_count'])
                          for item in sites['items']],
                         [('site-manual-repeat', 2)])

        # Even with two identical history rows, fuel/runway arithmetic uses a
        # single latest reading: never summed (not 370000 L / 64.28 h etc.).
        status, payload, headers, raw = self.runway(
            self.cookie_a, 'site-manual-repeat')
        self.assertEqual(status, 200, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(payload['tenant_id'], self.tenant_a)
        self.assertEqual(payload['reading_id'], second_reading['id'])
        self.assertEqual(payload['runway']['assumptions']['fuel_level_l'], 185000.0)
        self.assertEqual(payload['runway']['assumptions']['burn_lph'], 4200.0)
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(payload['runway']['hours_to_empty'], 44.05)
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'], 32.14)
        topup = next(item for item in payload['options']['items']
                     if item['id'] == 'emergency_topup')
        # Target sizing is from one 185000 L reading (not a doubled sum).
        self.assertEqual(topup['litres_needed_for_target'], 66600.0)
        self.assertTrue(payload['headline'].startswith('32.1 hours'))
        raw_text = raw.decode('utf-8')
        self.assertNotIn('370000', raw_text)
        self.assertNotIn('64.3 hours', raw_text)
        audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual([item['action'] for item in audit],
                         ['reading_manual', 'reading_manual'])

    def test_csv_reimport_of_exact_manual_reading_skips_without_double_count(self):
        status, created, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body('site-manual-csv'))
        self.assertEqual(status, 201, created)
        manual = created['reading']
        before_runway = self.runway(self.cookie_a, 'site-manual-csv')
        self.assertEqual(before_runway[0], 200, before_runway[1])
        before_list = self.list_readings(self.cookie_a, 'site-manual-csv')

        row = self.csv_row('site-manual-csv', self.measured, level=185000)
        status, payload, headers, raw = self.post_csv([row], self.cookie_a)
        self.assertEqual(status, 201, payload)
        self.assertEqual(set(payload),
                         {'imported', 'sites', 'readings', 'row_errors',
                          'duplicates'})
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['sites'], [])
        self.assertEqual(payload['readings'], [])
        self.assertEqual(payload['row_errors'], [])
        self.assertEqual(len(payload['duplicates']), 1)
        duplicate = payload['duplicates'][0]
        self.assertEqual(duplicate['row'], 2)
        self.assertEqual(duplicate['site_id'], 'site-manual-csv')
        self.assertEqual(duplicate['measured_at'], self.measured)
        self.assertEqual(duplicate['existing_reading_id'], manual['id'])
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(raw.decode('utf-8').count(manual['id']), 1)
        # Nothing was added; manual reading/list/runway stay exactly as before.
        self.assertEqual(self.list_readings(self.cookie_a, 'site-manual-csv'),
                         before_list)
        status, after_payload, _headers, _raw = self.runway(
            self.cookie_a, 'site-manual-csv')
        self.assertEqual(status, 200, after_payload)
        self.assertEqual(after_payload['reading_id'], manual['id'])
        self.assertEqual(after_payload['source'], 'manual')
        self.assertEqual(after_payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(
            {k: v for k, v in after_payload.items() if k != 'as_of'},
            {k: v for k, v in before_runway[1].items() if k != 'as_of'})
        audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual([item['action'] for item in audit],
                         ['csv_import_duplicates_skipped', 'reading_manual'])
        self.assertEqual(audit[0]['detail']['imported'], 0)
        self.assertEqual(audit[0]['detail']['duplicates'], 1)
        self.assertEqual(audit[0]['detail']['duplicate_rows'], [duplicate])
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_conflicting_in_file_duplicate_rejected_generic_atomic_no_leak(self):
        # Same site + UTC instant with conflicting fuel values, alongside a
        # separate valid leading row; whole upload must reject atomically.
        rows = [
            self.csv_row('site-valid-leading', self.measured, level=180000),
            self.csv_row('site-conflict', self.measured, level=185000),
            self.csv_row('site-conflict', self.measured, level=160000),
        ]
        status, payload, headers, raw = self.post_csv(rows, self.cookie_a)
        self.assertEqual(status, 422, payload)
        self.assertEqual(set(payload),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(payload['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual([item['row'] for item in payload['row_errors']], [4])
        self.assertIn('duplicate site_id and measured_at in file',
                      ' '.join(payload['row_errors'][0]['errors']))
        raw_text = raw.decode('utf-8')
        for marker in ('site-valid-leading', 'site-conflict', '185000', '160000',
                       '180000', 'Traceback', 'sqlite', '<'):
            self.assertNotIn(marker, raw_text)
        self.assertLess(len(raw_text), 2048)
        self.assertEqual(self.list_readings(self.cookie_a), {'items': [], 'count': 0})
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]['action'], 'csv_import_rejected')
        self.assertEqual(audit[0]['detail'], {'reason': 'row_errors', 'count': 1})
        audit_blob = json.dumps(audit)
        for marker in ('site-valid-leading', 'site-conflict', '185000', '160000'):
            self.assertNotIn(marker, audit_blob)

    def test_cross_tenant_conflicting_duplicate_isolated_no_foreign_reference(self):
        # Tenant A owns manual row; tenant B imports a conflicting same-site/
        # same-instant row (different fuel value), which is its own valid row.
        status, created_a, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body('site-shared', level=185000))
        self.assertEqual(status, 201, created_a)
        manual_a_id = created_a['reading']['id']
        conflict_row = self.csv_row('site-shared', self.measured, level=111000)
        status, first_b, _headers, _raw = self.post_csv(
            [conflict_row], self.cookie_b)
        self.assertEqual(status, 201, first_b)
        self.assertEqual(first_b['imported'], 1)
        self.assertEqual(first_b['duplicates'], [])
        reading_b = first_b['readings'][0]
        self.assertNotEqual(reading_b['id'], manual_a_id)
        self.assertEqual(reading_b['tenant_id'], self.tenant_b)
        self.assertEqual(reading_b['fuel_level_l'], 111000.0)
        self.assertEqual(reading_b['source'], 'csv_import')

        # B's exact re-import skips against B's id only; A remains untouched.
        status, second_b, _headers, raw_b = self.post_csv(
            [conflict_row], self.cookie_b)
        self.assertEqual(status, 201, second_b)
        self.assertEqual(second_b['imported'], 0)
        self.assertEqual(second_b['duplicates'], [{
            'row': 2, 'site_id': 'site-shared',
            'measured_at': self.measured,
            'existing_reading_id': reading_b['id'],
        }])
        b_text = json.dumps(second_b) + raw_b.decode('utf-8')
        self.assertNotIn(manual_a_id, b_text)
        self.assertNotIn(self.tenant_a, b_text)
        self.assertEqual(len(self.list_readings(self.cookie_b, 'site-shared')
                             ['items']), 1)

        # A re-importing its own manual row skips against A's manual id only.
        a_row = self.csv_row('site-shared', self.measured, level=185000)
        status, a_import, _headers, raw_a = self.post_csv([a_row], self.cookie_a)
        self.assertEqual(status, 201, a_import)
        self.assertEqual(a_import['imported'], 0)
        self.assertEqual(a_import['duplicates'][0]['existing_reading_id'],
                         manual_a_id)
        a_text = json.dumps(a_import) + raw_a.decode('utf-8')
        self.assertNotIn(reading_b['id'], a_text)
        self.assertNotIn(self.tenant_b, a_text)

        # Each tenant's runway uses only its own reading/value, never the other
        # tenant's conflicting value or duplicate history.
        status, runway_a, _headers, _raw = self.runway(
            self.cookie_a, 'site-shared')
        self.assertEqual(status, 200, runway_a)
        self.assertEqual(runway_a['tenant_id'], self.tenant_a)
        self.assertEqual(runway_a['reading_id'], manual_a_id)
        self.assertEqual(runway_a['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(runway_a['runway']['assumptions']['fuel_level_l'], 185000.0)
        status, runway_b, _headers, _raw = self.runway(
            self.cookie_b, 'site-shared')
        self.assertEqual(status, 200, runway_b)
        self.assertEqual(runway_b['tenant_id'], self.tenant_b)
        self.assertEqual(runway_b['reading_id'], reading_b['id'])
        self.assertEqual(runway_b['runway']['hours_to_reserve'], 14.52)
        self.assertEqual(runway_b['runway']['assumptions']['fuel_level_l'], 111000.0)
        self.assertNotIn(self.tenant_a, json.dumps(runway_b))
        self.assertNotIn(self.tenant_b, json.dumps(runway_a))
        self.assertNotIn('111000', json.dumps(runway_a))
        self.assertNotIn('185000', json.dumps(runway_b))

        a_audit_blob = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_a, limit=500))
        b_audit_blob = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_b, limit=500))
        self.assertNotIn(reading_b['id'], a_audit_blob)
        self.assertNotIn(self.tenant_b, a_audit_blob)
        self.assertNotIn(manual_a_id, b_audit_blob)
        self.assertNotIn(self.tenant_a, b_audit_blob)


if __name__ == '__main__':
    unittest.main()
