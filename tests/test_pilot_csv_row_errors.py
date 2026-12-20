"""A127 focused proof: pilot CSV import row-level error reporting.

Audit summary (existing coverage cited, not duplicated):
- All-or-nothing CSV policy and row-error envelope: ``docs/pilot-api-wiring.md:134-140``;
  parser/validator limits and row errors in ``corridor_lifeline/fuel_ingestion.py:54-165,297-359``;
  HTTP atomic rejection/import path in ``corridor_lifeline/mining_server.py:694-737,1384-1408``.
- A58 limits/malformed/oversized proof: ``tests/test_backend_contract.py:738-780``
  (header/row errors, malformed rows, atomic count zero, row error shape);
  oversized/malformed parser cases ``tests/test_pilot_http.py:799-812``,
  ``tests/test_fuel_ingestion.py:137-154``,
  ``tests/test_ingestion_runway_integrity.py:204-246,491-512``.
- A102 format-variant mixed valid/error/quoted-newline atomic proof and
  no secret/site echo: ``tests/test_pilot_csv_format_variants.py:252-307``;
  A91 mixed valid/invalid site-id atomic proof: ``tests/test_pilot_site_lifecycle.py:150-245``.
- A49/A122 duplicate/idempotency proof: ``tests/test_csv_reimport_idempotency.py:58-290``,
  ``tests/test_pilot_ingestion_idempotency.py:146-330``; concurrent import
  proof in ``tests/test_pilot_csv_format_variants.py``/A65 evidence and
  ``tests/test_pilot_contention_soak.py`` (unchanged).
- Pilot has no separate site registry: valid site ids are implicit from
  accepted readings, and site creation happens only on accepted writes
  (``tests/test_pilot_site_lifecycle.py:108-148``).

Uncovered gap covered here only, with synthetic temp SQLite/loopback HTTP:
- one mixed batch with valid rows (including a brand-new implicit site and an
  existing site) plus all requested error families (bad timestamp, non-numeric
  litres, negative litres, huge litres, missing required fields, blank site),
  asserting exact row numbers/error lists, accepted=0/rejected row count,
  bounded generic envelope, no secret/other-tenant/stack/value leak, zero
  reading/site/runway effect, and idempotent rejection on identical re-import;
- brand-new unknown site id on an otherwise valid CSV imports once, creates
  the implicit site with exact runway, and identical re-import skips without
  double-counting.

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

TOKEN = 'r' * 32
PASSWORD_A = 'correct-horse-A127-a'
PASSWORD_B = 'correct-horse-A127-b'
EMAIL_A = 'synthetic-a127-a@example.invalid'
EMAIL_B = 'synthetic-a127-b@example.invalid'
HEADER = ','.join(TEMPLATE_HEADER)


class PilotCsvRowErrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.measured = (self.now - timedelta(hours=1)).isoformat()
        self.earlier = (self.now - timedelta(hours=3)).isoformat()
        self.tenant_a = self.service.auth.create_tenant('Synthetic A127 Operator A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A127 Operator B')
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

    def reading_body(self, site_id, *, measured_at=None, level=185000,
                     capacity=500000, burn=4200, reserve=50000):
        return {
            'site_id': site_id,
            'measured_at': measured_at or self.measured,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }

    def add_manual(self, cookie, site_id, **kwargs):
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=cookie,
            body=self.reading_body(site_id, **kwargs))
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def post_csv(self, text, cookie):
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

    @staticmethod
    def fields(*values):
        return ','.join(str(value) for value in values)

    def test_mixed_valid_and_row_error_batch_atomic_counts_shape_no_leak_idempotent(self):
        # Seed tenant A with an existing reading/runway and tenant B with a
        # secret site/reading that must never appear in A's error output.
        existing = self.add_manual(
            self.cookie_a, 'site-existing', measured_at=self.earlier,
            level=150000)
        secret_site = 'secret-other-tenant-site'
        secret_b = self.add_manual(
            self.cookie_b, secret_site, measured_at=self.measured,
            level=222000)
        b_before_readings = self.service.pilot_store.export_readings(self.tenant_b)
        b_before_audit = self.service.pilot_store.list_audit(self.tenant_b, limit=500)
        before_a_readings = self.service.pilot_store.export_readings(self.tenant_a)
        before_a_sites = self.service.pilot_store.list_sites(self.tenant_a)
        before_a_runway_wire = self.runway(self.cookie_a, 'site-existing')
        self.assertEqual(before_a_runway_wire[0], 200)
        self.assertEqual(before_a_runway_wire[1]['runway']['hours_to_reserve'], 23.81)
        before_a_audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)

        rows = [
            self.fields('site-brand-new', self.measured, '500000', '180000',
                        '4200', '50000', '', '', ''),
            self.fields('site-existing', self.measured, '500000', '200000',
                        '4200', '50000', '', '', ''),
            self.fields(secret_site, 'secret-ts-marker', '500000', '185000',
                        '4200', '50000', '', '', ''),
            self.fields('site-bad-number', self.measured, '500000',
                        'secret-number-marker', '4200', '50000', '', '', ''),
            self.fields('site-negative-litres', self.measured, '500000',
                        '-5', '4200', '50000', '', '', ''),
            self.fields('site-huge-litres', self.measured, '500000',
                        '999999999999', '4200', '50000', '', '', ''),
            self.fields('site-missing-fields', self.measured, '', '', '',
                        '', '', '', ''),
            self.fields('', self.measured, '500000', '185000', '4200',
                        '50000', '', '', ''),
        ]
        text = '\n'.join([HEADER, *rows]) + '\n'
        expected_errors = {
            4: ['measured_at is not a valid ISO timestamp'],
            5: ['fuel_level_l must be a number'],
            6: ['fuel_level_l must be zero or more'],
            7: ['fuel_level_l cannot be more than tank_capacity_l'],
            8: ['tank_capacity_l is missing', 'fuel_level_l is missing',
                'burn_lph is missing', 'reserve_l is missing'],
            9: ['site_id is missing'],
        }
        clean_markers = (
            'site-brand-new', 'site-existing', 'secret-other-tenant-site',
            'site-bad-number', 'site-negative-litres', 'site-huge-litres',
            'site-missing-fields', 'secret-ts-marker', 'secret-number-marker',
            '999999999999', self.tenant_b, EMAIL_B, secret_b['id'],
            'Traceback', 'sqlite', 'File "', '<',
        )

        def assert_rejected_unchanged(first_payload=None):
            status, payload, headers, raw = self.post_csv(text, self.cookie_a)
            self.assertEqual(status, 422, payload)
            self.assertEqual(set(payload),
                             {'error', 'row_errors', 'imported', 'request_id'})
            self.assertEqual(payload['error'],
                             'CSV contains row errors; no rows imported')
            self.assertEqual(payload['imported'], 0)
            self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
            self.assertIsNone(headers.get('Set-Cookie'))
            self.assertEqual([item['row'] for item in payload['row_errors']],
                             [4, 5, 6, 7, 8, 9])
            for item in payload['row_errors']:
                self.assertEqual(set(item), {'row', 'errors'})
                self.assertIsInstance(item['row'], int)
                self.assertEqual(item['errors'], expected_errors[item['row']])
            self.assertEqual(len(rows), 8)  # 2 would-be-valid + 6 error rows
            self.assertEqual(len(payload['row_errors']), 6)
            raw_text = raw.decode('utf-8')
            self.assertLess(len(raw_text), 4096)
            for marker in clean_markers:
                self.assertNotIn(marker, raw_text)
            if first_payload is not None:
                self.assertNotEqual(payload['request_id'],
                                    first_payload['request_id'])
            return payload

        first = assert_rejected_unchanged()
        # Whole mixed batch rejected: no valid/new row stored, no new implicit
        # site, existing readings/runway unchanged (exact zero accepted effect).
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a),
                         before_a_readings)
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a),
                         before_a_sites)
        self.assertEqual([site['site_id'] for site in before_a_sites],
                         ['site-existing'])
        self.assertEqual(self.list_readings(self.cookie_a), {
            'items': [existing], 'count': 1})
        status, missing_payload, _headers, _raw = self.runway(
            self.cookie_a, 'site-brand-new')
        self.assertEqual(status, 404)
        self.assertEqual(
            {k: v for k, v in missing_payload.items() if k != 'request_id'},
            {'error': 'No ingested readings for this site'})
        status, after_wire, _headers, _raw = self.runway(
            self.cookie_a, 'site-existing')
        self.assertEqual(status, 200, after_wire)
        self.assertEqual(
            {k: v for k, v in after_wire.items() if k != 'as_of'},
            {k: v for k, v in before_a_runway_wire[1].items() if k != 'as_of'})
        self.assertEqual(after_wire['runway']['hours_to_reserve'], 23.81)
        self.assertEqual(after_wire['reading_id'], existing['id'])
        # Tenant B untouched; A audit has exactly one bounded rejection row.
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         b_before_readings)
        self.assertEqual(self.service.pilot_store.list_audit(self.tenant_b, limit=500),
                         b_before_audit)
        audit_a = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        new_audit = audit_a[:len(audit_a) - len(before_a_audit)]
        self.assertEqual(len(new_audit), 1)
        self.assertEqual(new_audit[0]['tenant_id'], self.tenant_a)
        self.assertEqual(new_audit[0]['actor'], EMAIL_A)
        self.assertEqual(new_audit[0]['action'], 'csv_import_rejected')
        self.assertIsNone(new_audit[0]['entity_id'])
        self.assertEqual(new_audit[0]['detail'],
                         {'reason': 'row_errors', 'count': 6})
        new_audit_blob = json.dumps(new_audit)
        for marker in clean_markers:
            self.assertNotIn(marker, new_audit_blob)
        full_audit_blob = json.dumps(audit_a)
        for marker in clean_markers:
            if marker == 'site-existing':
                continue  # legitimately present in A's prior seeded reading audit
            self.assertNotIn(marker, full_audit_blob)

        # Re-importing the exact same mixed batch is idempotent: identical
        # generic row errors, no stored rows/sites, no runway change, no leak.
        assert_rejected_unchanged(first)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a),
                         before_a_readings)
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a),
                         before_a_sites)
        status, after_again, _headers, _raw = self.runway(
            self.cookie_a, 'site-existing')
        self.assertEqual(status, 200, after_again)
        self.assertEqual(
            {k: v for k, v in after_again.items() if k != 'as_of'},
            {k: v for k, v in before_a_runway_wire[1].items() if k != 'as_of'})
        audit_after = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual(len(audit_after), len(audit_a) + 1)
        self.assertEqual(audit_after[0]['action'], 'csv_import_rejected')
        self.assertEqual(audit_after[0]['detail'],
                         {'reason': 'row_errors', 'count': 6})
        self.assertEqual(self.service.pilot_store.list_audit(self.tenant_b, limit=500),
                         b_before_audit)
        new_rejections = audit_after[:len(audit_after) - len(before_a_audit)]
        self.assertEqual(len(new_rejections), 2)
        rejection_blob = json.dumps(new_rejections)
        for marker in clean_markers:
            self.assertNotIn(marker, rejection_blob)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_new_unknown_site_valid_batch_creates_once_and_reimport_is_idempotent(self):
        # Pilot sites are implicit (no separate registry): an unseen valid site
        # id is accepted on a valid batch and creates the site exactly once.
        secret_b = self.add_manual(
            self.cookie_b, 'other-tenant-only', measured_at=self.measured,
            level=222000)
        b_before_readings = self.service.pilot_store.export_readings(self.tenant_b)
        b_before_audit = self.service.pilot_store.list_audit(self.tenant_b, limit=500)
        row = self.fields('site-never-seen-before', self.measured, '500000',
                          '185000', '4200', '50000', '', '', '')
        text = HEADER + '\n' + row + '\n'
        status, first, headers, raw = self.post_csv(text, self.cookie_a)
        self.assertEqual(status, 201, first)
        self.assertEqual(set(first),
                         {'imported', 'sites', 'readings', 'row_errors',
                          'duplicates'})
        self.assertEqual(first['imported'], 1)
        self.assertEqual(first['sites'], ['site-never-seen-before'])
        self.assertEqual(first['row_errors'], [])
        self.assertEqual(first['duplicates'], [])
        self.assertIsNone(headers.get('Set-Cookie'))
        reading = first['readings'][0]
        self.assertEqual(reading['site_id'], 'site-never-seen-before')
        self.assertEqual(reading['tenant_id'], self.tenant_a)
        self.assertEqual(reading['source'], 'csv_import')
        self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(reading['runway']['hours_to_empty'], 44.05)
        self.assertEqual(reading['fuel_level_l'], 185000.0)
        self.assertEqual(reading['burn_lph'], 4200.0)
        self.assertEqual(reading['reserve_l'], 50000.0)
        for marker in (self.tenant_b, EMAIL_B, secret_b['id'],
                       'other-tenant-only', 'Traceback', 'sqlite'):
            self.assertNotIn(marker, raw.decode('utf-8'))

        sites = self.request('/api/pilot/sites', cookie=self.cookie_a)[1]
        self.assertEqual(sites['count'], 1)
        self.assertEqual(sites['items'][0]['site_id'], 'site-never-seen-before')
        self.assertEqual(sites['items'][0]['reading_count'], 1)
        before_runway = self.runway(self.cookie_a, 'site-never-seen-before')
        self.assertEqual(before_runway[0], 200)
        self.assertEqual(before_runway[1]['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(before_runway[1]['options']['baseline']['hours_to_reserve'],
                         32.14)
        self.assertEqual(before_runway[1]['reading_id'], reading['id'])

        # Exact re-import of the same valid batch is idempotent: no new reading
        # row, site count stays 1, runway/IDs unchanged, duplicate references
        # the first stored row, no cross-tenant reference.
        status, second, _headers, raw = self.post_csv(text, self.cookie_a)
        self.assertEqual(status, 201, second)
        self.assertEqual(second['imported'], 0)
        self.assertEqual(second['sites'], [])
        self.assertEqual(second['readings'], [])
        self.assertEqual(second['row_errors'], [])
        self.assertEqual(second['duplicates'], [{
            'row': 2, 'site_id': 'site-never-seen-before',
            'measured_at': self.measured,
            'existing_reading_id': reading['id'],
        }])
        second_text = json.dumps(second) + raw.decode('utf-8')
        for marker in (self.tenant_b, EMAIL_B, secret_b['id'],
                       'other-tenant-only', 'Traceback', 'sqlite'):
            self.assertNotIn(marker, second_text)
        self.assertEqual(self.list_readings(self.cookie_a),
                         {'items': [reading], 'count': 1})
        status, after_runway, _headers, _raw = self.runway(
            self.cookie_a, 'site-never-seen-before')
        self.assertEqual(status, 200, after_runway)
        self.assertEqual(
            {k: v for k, v in after_runway.items() if k != 'as_of'},
            {k: v for k, v in before_runway[1].items() if k != 'as_of'})
        self.assertEqual(after_runway['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(after_runway['reading_id'], reading['id'])
        audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual([item['action'] for item in audit],
                         ['csv_import_duplicates_skipped', 'reading_csv_import'])
        self.assertEqual(audit[0]['detail']['imported'], 0)
        self.assertEqual(audit[0]['detail']['duplicates'], 1)
        self.assertEqual(audit[0]['detail']['duplicate_rows'], second['duplicates'])
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         b_before_readings)
        self.assertEqual(self.service.pilot_store.list_audit(self.tenant_b, limit=500),
                         b_before_audit)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()
