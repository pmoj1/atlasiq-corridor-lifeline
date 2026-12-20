"""A102 focused proof: pilot CSV import header/format variant boundaries.

Audit summary (covered elsewhere, not duplicated here):
- Extra unknown/duplicate columns and missing required columns are rejected
  atomically with row-1 errors (``tests/test_backend_contract.py:742-780``,
  ``tests/test_fuel_ingestion.py:58-61,120-127``).
- BOM handling is directly unit-tested for ``parse_csv`` (``tests/
  test_fuel_ingestion.py:146-154``), blank lines are skipped and count as
  records not physical lines (``tests/test_ingestion_runway_integrity.py:204-246``),
  and a quoted-newline invalid site is counted per record rather than per
  physical line (``tests/test_ingestion_runway_integrity.py:225-230``).
- Quoted thousands separators are unit-tested directly in ``validate_reading``
  (``tests/test_ingestion_runway_integrity.py:167-169``).

This file covers the remaining uncovered boundaries only, over the live
loopback HTTP import service and synthetic temp SQLite:
- BOM + whitespace-padded headers accepted on the HTTP import path; uppercase
  headers rejected atomically with a generic bounded 422 envelope;
- reordered columns imported by header name, and required-six-only files
  omitting optional delivery columns imported with safe delivery defaults;
- CRLF line endings, trailing blank/whitespace-only lines, quoted comma text
  and quoted thousands numbers, and padded numbers/timestamps normalized;
- quoted-newline records rejected atomically with physical row numbers and
  zero partial writes;
- tenant isolation for variant imports plus atomic rejection of an extra
  spoofed ``tenant_id`` column without derived-tenant override.

Synthetic temp SQLite/loopback only; no production changes, secrets, deployment,
provider calls, package installs or buyer contact.
"""
import csv
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import io
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService

TOKEN = 'u' * 32
PASSWORD_A = 'correct-horse-A102-a'
PASSWORD_B = 'correct-horse-A102-b'
EMAIL_A = 'synthetic-a102-a@example.invalid'
EMAIL_B = 'synthetic-a102-b@example.invalid'
HEADER = ','.join(TEMPLATE_HEADER)


class PilotCsvFormatVariantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.measured_dt = (datetime.now(timezone.utc)
                            - timedelta(hours=2)).replace(microsecond=0)
        self.past = self.measured_dt.isoformat()
        self.delivery = (self.measured_dt + timedelta(hours=5)).isoformat()
        self.tenant_a = self.service.auth.create_tenant('Synthetic A102 Operator A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A102 Operator B')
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

    def post_csv(self, raw, cookie=None):
        return self.request('/api/pilot/readings/import', raw=raw,
                            cookie=self.cookie_a if cookie is None else cookie)

    @staticmethod
    def csv_row(site_id, measured_at, capacity='500000', level='185000',
                burn='4200', reserve='50000', next_at='', next_l='',
                confirmed=''):
        return ','.join(str(value) for value in (
            site_id, measured_at, capacity, level, burn, reserve,
            next_at, next_l, confirmed))

    def list_readings(self, cookie):
        status, payload, _headers = self.request('/api/pilot/readings', cookie=cookie)
        self.assertEqual(status, 200, payload)
        return payload

    def assert_generic_422(self, response, expected_imported=0):
        status, payload, headers = response
        self.assertEqual(status, 422, payload)
        self.assertEqual(set(payload),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(payload['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], expected_imported)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertIsInstance(payload['row_errors'], list)
        self.assertTrue(payload['row_errors'])
        for item in payload['row_errors']:
            self.assertEqual(set(item), {'row', 'errors'})
            self.assertIsInstance(item['row'], int)
            self.assertIsInstance(item['errors'], list)
            self.assertTrue(item['errors'])
        return payload

    def test_header_bom_whitespace_and_case_policy(self):
        # BOM + whitespace around header names is accepted on the HTTP import
        # path; stored header names are trimmed to the canonical template.
        padded_header = '\ufeff' + (
            ' site_id , measured_at ,tank_capacity_l,fuel_level_l,burn_lph,'
            'reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed')
        row = self.csv_row('site-bom-whitespace', self.past)
        status, payload, headers = self.post_csv(padded_header + '\n' + row + '\n')
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 1)
        self.assertEqual(payload['sites'], ['site-bom-whitespace'])
        self.assertEqual(payload['row_errors'], [])
        self.assertEqual(payload['readings'][0]['site_id'], 'site-bom-whitespace')
        self.assertEqual(payload['readings'][0]['tenant_id'], self.tenant_a)

        # Uppercase headers are case-sensitive and rejected atomically as
        # missing required columns, even with a would-be-valid row present.
        before = self.list_readings(self.cookie_a)
        upper_text = (HEADER.upper() + '\n'
                      + self.csv_row('site-uppercase', self.past) + '\n')
        status, payload, headers = self.post_csv(upper_text)
        self.assertEqual(status, 422)
        self.assertEqual(set(payload),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(payload['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertEqual(payload['row_errors'][0]['row'], 1)
        self.assertIn('missing column(s)',
                      payload['row_errors'][0]['errors'][0])
        raw_response = json.dumps(payload)
        self.assertNotIn('site-uppercase', raw_response)
        self.assertEqual(self.list_readings(self.cookie_a), before)
        self.assertEqual(
            [site['site_id'] for site in
             self.service.pilot_store.list_sites(self.tenant_a)],
            ['site-bom-whitespace'])

    def test_reordered_and_missing_optional_columns_import_by_name(self):
        # Full template columns in reverse order and values in matching reverse
        # order must map by header name, including optional delivery fields.
        values = {
            'site_id': 'site-reordered',
            'measured_at': self.past,
            'tank_capacity_l': '420000',
            'fuel_level_l': '123000',
            'burn_lph': '3100',
            'reserve_l': '40000',
            'next_delivery_at': self.delivery,
            'next_delivery_l': '80000',
            'delivery_confirmed': 'yes',
        }
        reversed_header = ','.join(reversed(TEMPLATE_HEADER))
        reversed_row = ','.join(values[name]
                                for name in reversed(TEMPLATE_HEADER))
        status, payload, _headers = self.post_csv(
            reversed_header + '\n' + reversed_row + '\n')
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 1)
        reading = payload['readings'][0]
        self.assertEqual(reading['site_id'], 'site-reordered')
        self.assertEqual(reading['measured_at'], self.past)
        self.assertEqual(reading['tank_capacity_l'], 420000.0)
        self.assertEqual(reading['fuel_level_l'], 123000.0)
        self.assertEqual(reading['burn_lph'], 3100.0)
        self.assertEqual(reading['reserve_l'], 40000.0)
        self.assertEqual(reading['next_delivery_at'], self.delivery)
        self.assertEqual(reading['next_delivery_l'], 80000.0)
        self.assertTrue(reading['delivery_confirmed'])
        self.assertTrue(
            reading['runway']['assumptions']['confirmed_delivery_counted'])

        # Optional delivery columns may be omitted entirely; only the six
        # required template columns are needed and delivery defaults are safe.
        required_header = ','.join(TEMPLATE_HEADER[:6])
        required_row = ','.join(['site-required-six', self.past, '300000',
                                 '100000', '2000', '20000'])
        status, payload, _headers = self.post_csv(
            required_header + '\n' + required_row + '\n')
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 1)
        reading = payload['readings'][0]
        self.assertEqual(reading['site_id'], 'site-required-six')
        self.assertEqual(reading['tank_capacity_l'], 300000.0)
        self.assertEqual(reading['fuel_level_l'], 100000.0)
        self.assertEqual(reading['burn_lph'], 2000.0)
        self.assertEqual(reading['reserve_l'], 20000.0)
        self.assertIsNone(reading['next_delivery_at'])
        self.assertIsNone(reading['next_delivery_l'])
        self.assertFalse(reading['delivery_confirmed'])

    def test_crlf_trailing_blanks_quoted_commas_and_padded_values(self):
        # CRLF line endings with trailing blank and whitespace-only records are
        # accepted; blank lines are skipped and not stored as readings.
        crlf = (HEADER + '\r\n'
                + self.csv_row('site-crlf', self.past) + '\r\n'
                + '\r\n   \r\n\t\r\n')
        status, payload, _headers = self.post_csv(crlf)
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 1)
        self.assertEqual(payload['sites'], ['site-crlf'])
        self.assertEqual(payload['row_errors'], [])

        # Quoted comma in site text and quoted thousands separators in numbers
        # are accepted; surrounding padding is trimmed/normalized.
        out = io.StringIO()
        writer = csv.writer(out, lineterminator='\r\n')
        writer.writerow(TEMPLATE_HEADER)
        writer.writerow(['  site-pad,comma  ', f' {self.past} ',
                         ' 500,000 ', '185,000', ' 4,200 ', '50,000',
                         '', '', ''])
        status, payload, _headers = self.post_csv(out.getvalue())
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 1)
        reading = payload['readings'][0]
        self.assertEqual(reading['site_id'], 'site-pad,comma')
        self.assertEqual(reading['measured_at'], self.past)
        self.assertEqual(reading['tank_capacity_l'], 500000.0)
        self.assertEqual(reading['fuel_level_l'], 185000.0)
        self.assertEqual(reading['burn_lph'], 4200.0)
        self.assertEqual(reading['reserve_l'], 50000.0)
        self.assertIsNone(reading['next_delivery_at'])
        self.assertFalse(reading['delivery_confirmed'])
        self.assertEqual(
            [site['site_id'] for site in
             self.service.pilot_store.list_sites(self.tenant_a)],
            ['site-crlf', 'site-pad,comma'])

    def test_quoted_newline_rejects_atomically_with_physical_row_numbers(self):
        # The quoted newline is one CSV record (physical lines 2-3); the next
        # invalid row starts on physical line 5, with valid rows around them.
        multiline_bad = (
            f'"site\nmultiline",{self.past},500000,185000,4200,50000,,,')
        good_after_multiline = self.csv_row(
            'site-valid-after-newline', self.past)
        bad_level = self.csv_row(
            'site-bad-level', self.past, level='999999')
        good_final = self.csv_row('site-valid-final', self.past)
        text = '\n'.join([
            HEADER, multiline_bad, good_after_multiline, bad_level,
            good_final,
        ]) + '\n'
        payload = self.assert_generic_422(self.post_csv(text))
        self.assertEqual([item['row'] for item in payload['row_errors']],
                         [2, 5])
        self.assertIn('site_id',
                      ' '.join(payload['row_errors'][0]['errors']))
        self.assertIn('fuel_level_l',
                      ' '.join(payload['row_errors'][1]['errors']))
        self.assertNotIn('site-valid-after-newline', json.dumps(payload))
        self.assertNotIn('site-valid-final', json.dumps(payload))
        # Whole upload is rejected: neither valid row nor bad row is stored.
        self.assertEqual(self.list_readings(self.cookie_a),
                         {'items': [], 'count': 0})
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]['action'], 'csv_import_rejected')
        self.assertIsNone(audit[0]['entity_id'])
        self.assertEqual(audit[0]['detail'], {'reason': 'row_errors', 'count': 2})
        audit_blob = json.dumps(audit)
        for raw_value in ('site-valid-after-newline', 'site-valid-final',
                          'site\nmultiline', 'site-bad-level'):
            self.assertNotIn(raw_value, audit_blob)

    def test_variant_import_tenant_isolation_and_spoofed_tenant_column_rejected(self):
        # Seed tenant B with a normal row; snapshot B via direct store/HTTP
        # before tenant A imports a variant-format file for its own tenant.
        status, seeded, _headers = self.request(
            '/api/pilot/readings', cookie=self.cookie_b, body={
                'site_id': 'site-shared', 'measured_at': self.past,
                'tank_capacity_l': 500000, 'fuel_level_l': 222000,
                'burn_lph': 4200, 'reserve_l': 50000,
            })
        self.assertEqual(status, 201, seeded)
        b_before_readings = self.service.pilot_store.list_readings(
            self.tenant_b, limit=500)
        b_before_export = self.service.pilot_store.export_readings(self.tenant_b)
        b_before_sites = self.request('/api/pilot/sites',
                                      cookie=self.cookie_b)[1]
        b_before_audit = self.service.pilot_store.list_audit(
            self.tenant_b, limit=500)

        out = io.StringIO()
        out.write('\ufeff')
        writer = csv.writer(out, lineterminator='\r\n')
        writer.writerow(TEMPLATE_HEADER)
        writer.writerow(['  site-tenant-a  ', f' {self.past} ',
                         ' 500,000 ', '185,000', 4200, 50000, '', '', ''])
        variant = out.getvalue() + '\r\n'
        status, payload, _headers = self.post_csv(
            variant, cookie=self.cookie_a)
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 1)
        self.assertEqual(payload['readings'][0]['site_id'], 'site-tenant-a')
        self.assertEqual(payload['readings'][0]['tenant_id'], self.tenant_a)
        self.assertEqual(payload['readings'][0]['actor'], EMAIL_A)

        # Tenant B's data, sites, export rows and audit are untouched.
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_b, limit=500), b_before_readings)
        self.assertEqual(self.service.pilot_store.export_readings(
            self.tenant_b), b_before_export)
        self.assertEqual(self.request('/api/pilot/sites',
                                      cookie=self.cookie_b)[1],
                         b_before_sites)
        self.assertEqual(self.service.pilot_store.list_audit(
            self.tenant_b, limit=500), b_before_audit)
        b_readings = self.service.pilot_store.list_readings(
            self.tenant_b, limit=500)
        self.assertNotIn('site-tenant-a',
                         {item['site_id'] for item in b_readings})
        self.assertEqual({item['fuel_level_l'] for item in b_readings}, {222000.0})
        a_readings = self.service.pilot_store.list_readings(
            self.tenant_a, limit=500)
        self.assertEqual({item['site_id'] for item in a_readings},
                         {'site-tenant-a'})
        self.assertEqual({item['fuel_level_l'] for item in a_readings}, {185000.0})

        # Extra spoofed tenant_id column is rejected as unknown column at row 1,
        # zero rows written, tenant derived only from the session.
        spoof_header = HEADER + ',tenant_id'
        spoof_row = (self.csv_row('site-spoof', self.past)
                     + ',' + self.tenant_b)
        payload = self.assert_generic_422(
            self.post_csv(spoof_header + '\n' + spoof_row + '\n',
                          cookie=self.cookie_a))
        self.assertEqual(payload['row_errors'][0]['row'], 1)
        self.assertIn('unknown column(s)',
                      payload['row_errors'][0]['errors'][0])
        raw_response = json.dumps(payload)
        self.assertNotIn(self.tenant_b, raw_response)
        self.assertNotIn('site-spoof', raw_response)
        self.assertEqual(
            {item['site_id'] for item in
             self.service.pilot_store.list_readings(self.tenant_a, limit=500)},
            {'site-tenant-a'})
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_b, limit=500), b_before_readings)
        a_audit_blob = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_a, limit=500))
        self.assertNotIn(self.tenant_b, a_audit_blob)
        self.assertNotIn('site-spoof', a_audit_blob)
        # Tenant B's HTTP export still shows only B's own value/site.
        status, b_export, _headers = self.request(
            '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        b_text = b_export.decode('utf-8')
        self.assertIn('site-shared', b_text)
        self.assertIn('222000', b_text)
        self.assertNotIn('site-tenant-a', b_text)
        self.assertNotIn('185000', b_text)


if __name__ == '__main__':
    unittest.main()
