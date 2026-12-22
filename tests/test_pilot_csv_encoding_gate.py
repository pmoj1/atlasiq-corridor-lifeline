"""A495 pilot-gate proof: CSV encoding, line endings and unicode ingestion.

BACKEND/TESTS ONLY, synthetic temp SQLite + loopback HTTP only. **NOT YET
READY FOR PILOTS** retained.

Audit first (existing coverage composed rather than duplicated blindly):
- ``fuel_ingestion.parse_csv`` strips a leading UTF-8 BOM via
  ``text.lstrip('\\ufeff')``, decodes HTTP raw bytes with ``utf-8-sig``,
  validates header names against the fixed 9-column ``TEMPLATE_HEADER``, and
  validates every row through ``validate_reading`` before any import.
- Existing A49/A102/A122/A155/A158 tests prove CSV re-import dedupe, BOM +
  whitespace headers, CRLF, quoted commas, quoted-newline rejection with
  physical row numbers, mixed-row atomic 422s, tenant isolation and row
  limits. This gate file adds focused end-to-end proof of UTF-8 BOM + LF/CRLF,
  unicode site names through storage/export, invalid UTF-8/NUL/DEL control
  rejection, quoted-newline one-record parsing, and exact ``_MAX_FIELD``
  (4096) / parser field-limit rejection.
- Template audit: ``TEMPLATE_EXAMPLE``/``TEMPLATE_HEADER`` has nine fixed
  columns (site_id, measured_at, tank_capacity_l, fuel_level_l, burn_lph,
  reserve_l, next_delivery_at, next_delivery_l, delivery_confirmed) and **no
  notes/comment column**. Unknown columns are rejected at header row 1; this
  gate proves unicode site names round-trip and records the missing notes
  column honestly as a gate limitation rather than inventing a schema column.

Synthetic data only; no real people, customers, emails, secrets, network
provider calls, deployment, package installs or buyer contact.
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
from urllib.parse import quote
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import (
    TEMPLATE_HEADER,
    parse_csv,
)
from corridor_lifeline.mining_server import MiningService

ACCESS_TOKEN = 'r' * 32
EMAIL_A = 'synthetic.a495.alpha@example.invalid'
EMAIL_B = 'synthetic.a495.bravo@example.invalid'
PASSWORD_A = 'synthetic-a495-alpha-password-1'
PASSWORD_B = 'synthetic-a495-bravo-password-2'
HEADER = ','.join(TEMPLATE_HEADER)


class PilotCsvEncodingGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.service = MiningService(cls.tmp.name, ACCESS_TOKEN,
                                    auth_iterations=1000)
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0),
                                         cls.service.handler())
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.host = cls.base.split('//', 1)[1]
        cls._case_counter = 0

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.service.close()
        cls.tmp.cleanup()

    def setUp(self):
        type(self)._case_counter += 1
        suffix = self._case_counter
        self.email_a = f'synthetic.a495.{suffix}.a@example.invalid'
        self.email_b = f'synthetic.a495.{suffix}.b@example.invalid'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.measured = (self.now - timedelta(hours=2)).isoformat()
        self.delivery = (self.now + timedelta(hours=4)).isoformat()
        self.tenant_a = self.service.auth.create_tenant(
            f'Synthetic A495 Alpha Operator {suffix}')
        self.tenant_b = self.service.auth.create_tenant(
            f'Synthetic A495 Bravo Operator {suffix}')
        self.service.auth.create_user(self.tenant_a, self.email_a, PASSWORD_A,
                                      'admin')
        self.service.auth.create_user(self.tenant_b, self.email_b, PASSWORD_B,
                                      'admin')
        self.cookie_a = self._login(self.email_a, PASSWORD_A, self.tenant_a)
        self.cookie_b = self._login(self.email_b, PASSWORD_B, self.tenant_b)

    def _request(self, method, path, *, cookie='', raw=None, body=None,
                 content_type='text/csv; charset=utf-8'):
        headers = {
            'Host': self.host,
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw if isinstance(raw, bytes) else raw.encode('utf-8')
            headers['Content-Type'] = content_type
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        request = Request(self.base + path, data=data, headers=headers,
                          method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_response = response.read()
        content_type_header = response.headers.get('Content-Type') or ''
        if 'json' in content_type_header and raw_response:
            payload = json.loads(raw_response.decode('utf-8'))
        else:
            payload = raw_response
        return response.status, payload, response.headers, raw_response

    def _login(self, email, password, expected_tenant):
        status, payload, headers, _raw = self._request(
            'POST', '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload.get('error'))
        self.assertEqual(payload['principal']['tenant_id'], expected_tenant)
        return headers['Set-Cookie'].split(';', 1)[0]

    def _csv_text(self, rows, *, lineterminator='\r\n', bom=False,
                  header=HEADER):
        out = io.StringIO(newline='')
        out.write('\ufeff' if bom else '')
        out.write(header + lineterminator)
        writer = csv.writer(out, lineterminator=lineterminator)
        for row in rows:
            writer.writerow(row)
        return out.getvalue()

    def _row(self, site_id, *, level='185000', measured=None,
             delivery_at='', delivery_l='', confirmed=''):
        return [
            site_id, measured or self.measured, '500000', level, '4200',
            '50000', delivery_at, delivery_l, confirmed,
        ]

    def _readings(self, cookie=None):
        status, payload, _headers, _raw = self._request(
            'GET', '/api/pilot/readings?limit=500',
            cookie=cookie or self.cookie_a)
        self.assertEqual(status, 200, payload)
        return payload

    def _export_text(self, cookie=None):
        status, raw, headers, raw_bytes = self._request(
            'GET', '/api/pilot/export.csv', cookie=cookie or self.cookie_a)
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertNotIn('Set-Cookie', headers)
        return raw_bytes.decode('utf-8'), raw_bytes

    def _assert_no_secret_or_raw_echo(self, payload, headers, raw_bytes,
                                      extra=()):
        raw_text = raw_bytes.decode('utf-8', errors='replace')
        payload_text = json.dumps(payload, sort_keys=True)
        for marker in (*extra, PASSWORD_A, PASSWORD_B,
                       self.cookie_a.split('=', 1)[1],
                       self.cookie_b.split('=', 1)[1],
                       self.service.csrf, 'Traceback', 'sqlite3'):
            self.assertNotIn(marker, raw_text)
            self.assertNotIn(marker, payload_text)
        self.assertNotIn('Set-Cookie', headers)

    def test_utf8_bom_crlf_and_lf_imports_roundtrip_to_export(self):
        # HTTP raw UTF-8 BOM header + CRLF records.
        crlf_text = self._csv_text(
            [self._row('site-a495-bom-crlf')], lineterminator='\r\n', bom=True)
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=crlf_text.encode('utf-8'))
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 1)
        self.assertEqual(payload['row_errors'], [])
        self.assertEqual(payload['sites'], ['site-a495-bom-crlf'])
        self.assertEqual(payload['readings'][0]['site_id'], 'site-a495-bom-crlf')
        self.assertNotIn('Set-Cookie', headers)

        # HTTP raw LF without BOM.
        lf_text = self._csv_text(
            [self._row('site-a495-lf')], lineterminator='\n', bom=False)
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_b,
            raw=lf_text.encode('utf-8'))
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 1)
        self.assertEqual(payload['sites'], ['site-a495-lf'])
        self.assertEqual(payload['readings'][0]['site_id'], 'site-a495-lf')
        self.assertNotIn('Set-Cookie', headers)

        # Direct parser accepts both BOM+CRLF and LF identically.
        direct_crlf, errors_crlf = parse_csv(crlf_text)
        direct_lf, errors_lf = parse_csv(lf_text)
        self.assertEqual((len(direct_crlf), errors_crlf), (1, []))
        self.assertEqual((len(direct_lf), errors_lf), (1, []))
        self.assertEqual(direct_crlf[0]['site_id'], 'site-a495-bom-crlf')
        self.assertEqual(direct_lf[0]['site_id'], 'site-a495-lf')

        # Stored own-tenant data and export canonicalize without BOM/mojibake.
        self.assertEqual(
            [item['site_id'] for item in self._readings(self.cookie_a)['items']],
            ['site-a495-bom-crlf'])
        self.assertEqual(
            [item['site_id'] for item in self._readings(self.cookie_b)['items']],
            ['site-a495-lf'])
        export_a, export_a_bytes = self._export_text(self.cookie_a)
        self.assertNotIn('\ufeff', export_a)
        self.assertTrue(export_a.startswith(HEADER + '\r\n'))
        parsed_export, errors = parse_csv(export_a)
        self.assertEqual(errors, [])
        self.assertEqual([row['site_id'] for row in parsed_export],
                         ['site-a495-bom-crlf'])
        self.assertIn(b'site-a495-bom-crlf', export_a_bytes)
        export_b, _raw_b = self._export_text(self.cookie_b)
        parsed_b, errors_b = parse_csv(export_b)
        self.assertEqual(errors_b, [])
        self.assertEqual([row['site_id'] for row in parsed_b],
                         ['site-a495-lf'])

    def test_unicode_site_names_roundtrip_and_notes_column_gap_is_honest(self):
        unicode_sites = [
            'Perth—East-现场-Ünïcode-🚚',
            'Münster, Süd — 站点-α',
        ]
        text = self._csv_text(
            [self._row(site) for site in unicode_sites],
            lineterminator='\r\n', bom=True)
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=text.encode('utf-8'))
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 2)
        self.assertEqual(payload['row_errors'], [])
        self.assertEqual([item['site_id'] for item in payload['readings']],
                         unicode_sites)
        self._assert_no_secret_or_raw_echo(payload, headers, raw)

        # Storage keeps the exact Unicode strings (no mojibake/replacement).
        stored = self.service.pilot_store.list_readings(self.tenant_a,
                                                        limit=500)
        self.assertEqual([item['site_id'] for item in stored],
                         list(reversed(unicode_sites)))
        for site_id in unicode_sites:
            self.assertNotIn('\ufffd', site_id)
            self.assertNotIn('Ã', site_id)
            self.assertNotIn('â€', site_id)
            self.assertEqual(
                [item['site_id'] for item in self.service.pilot_store.list_readings(
                    self.tenant_a, site_id)], [site_id])
        self.assertEqual([item['site_id'] for item in
                          self.service.pilot_store.list_sites(self.tenant_a)],
                         sorted(unicode_sites))

        # Export via HTTP is exact UTF-8, parseable, and site-filter export
        # handles percent-encoded Unicode site ids.
        export_text, export_bytes = self._export_text(self.cookie_a)
        self.assertNotIn('\ufffd', export_text)
        for site_id in unicode_sites:
            self.assertIn(site_id, export_text)
            self.assertIn(site_id.encode('utf-8'), export_bytes)
        parsed_export, errors = parse_csv(export_text)
        self.assertEqual(errors, [])
        self.assertEqual({row['site_id'] for row in parsed_export},
                         set(unicode_sites))
        for site_id in unicode_sites:
            status, raw_site, headers, raw_bytes = self._request(
                'GET', f'/api/pilot/sites/{quote(site_id, safe="")}/export.csv',
                cookie=self.cookie_a)
            self.assertEqual(status, 200, raw_site)
            site_text = raw_bytes.decode('utf-8')
            parsed_site, site_errors = parse_csv(site_text)
            self.assertEqual(site_errors, [])
            self.assertEqual([row['site_id'] for row in parsed_site], [site_id])
            self.assertNotIn('Set-Cookie', headers)
        # Other tenant's readings and export remain isolated.
        self.assertEqual(self._readings(self.cookie_b), {
            'items': [], 'count': 0})

        # Template has no notes/comment column: unknown notes column is
        # rejected fixed at header row 1, so no notes round-trip surface exists
        # to claim (recorded as an honest gate limitation in DONE).
        notes_text = (
            HEADER + ',notes\r\n'
            + ','.join(self._row('site-a495-notes')) + ',note-现场\r\n')
        status, rejected, headers, raw = self._request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_b,
            raw=notes_text.encode('utf-8'))
        self.assertEqual(status, 422, rejected)
        self.assertEqual(set(rejected),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(rejected['imported'], 0)
        self.assertEqual(rejected['row_errors'][0]['row'], 1)
        self.assertIn('unknown column(s)',
                      rejected['row_errors'][0]['errors'][0])
        self._assert_no_secret_or_raw_echo(
            rejected, headers, raw, ('site-a495-notes', 'note-现场'))
        self.assertEqual(self._readings(self.cookie_b), {
            'items': [], 'count': 0})

    def test_invalid_utf8_nul_and_control_chars_rejected_atomically_secret_free(self):
        # Invalid UTF-8 bytes fail at the HTTP boundary with fixed secret-free
        # 400 JSON; direct parser returns bounded row-0/fixed UTF-8 error.
        bad_bytes = (
            HEADER.encode('utf-8') + b'\r\n'
            + b'site-a495-\xff-SECRET,'
            + self.measured.encode('utf-8')
            + b',500000,185000,4200,50000,,,,\r\n')
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=bad_bytes, content_type='text/csv')
        self.assertEqual(status, 400, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], 'CSV must be valid UTF-8')
        self._assert_no_secret_or_raw_echo(
            payload, headers, raw, ('site-a495-', 'SECRET'))
        self.assertEqual(self._readings(self.cookie_a), {
            'items': [], 'count': 0})
        direct_readings, direct_errors = parse_csv('site-a495-\ud800')
        self.assertEqual(direct_readings, [])
        self.assertEqual(len(direct_errors), 1)
        self.assertEqual(direct_errors[0]['row'], 0)
        self.assertIn('valid UTF-8', direct_errors[0]['errors'][0])
        self.assertLess(len(repr(direct_errors)), 500)

        # Valid row + NUL/C0/DEL rows in the same upload: parser returns only
        # valid rows plus fixed row errors, while HTTP import rejects all rows
        # atomically (zero stored, no raw control/site echo).
        rows = [
            self._row('site-a495-valid-before'),
            self._row('site-a495-\x00-nul'),
            self._row('site-a495-\x01-ctl'),
            self._row('site-a495-\x7f-del'),
            self._row('site-a495-valid-control-field', level='185000\x00'),
        ]
        text = self._csv_text(rows, lineterminator='\r\n')
        direct_rows, direct_errors = parse_csv(text)
        self.assertEqual([row['site_id'] for row in direct_rows],
                         ['site-a495-valid-before'])
        self.assertEqual([item['row'] for item in direct_errors], [3, 4, 5, 6])
        for index in (0, 1, 2):
            self.assertIn('site_id must be at most 128 characters without '
                          'formula prefixes or control characters',
                          direct_errors[index]['errors'])
        self.assertIn('fuel_level_l must be a number', direct_errors[3]['errors'])
        status, rejected, headers, raw = self._request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=text.encode('utf-8'))
        self.assertEqual(status, 422, rejected)
        self.assertEqual(set(rejected),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(rejected['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(rejected['imported'], 0)
        self.assertEqual([item['row'] for item in rejected['row_errors']],
                         [3, 4, 5, 6])
        for item in rejected['row_errors']:
            self.assertEqual(set(item), {'row', 'errors'})
            self.assertTrue(item['errors'])
        self._assert_no_secret_or_raw_echo(
            rejected, headers, raw,
            ('site-a495', '\x00', '\x01', '\x7f', '185000'))
        self.assertEqual(self._readings(self.cookie_a), {
            'items': [], 'count': 0})
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual([item['action'] for item in audit],
                         ['csv_import_rejected', 'csv_import_rejected'])
        audit_blob = json.dumps(audit)
        for marker in ('site-a495', '\x00', '\x01', '\x7f'):
            self.assertNotIn(marker, audit_blob)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_quoted_fields_with_commas_and_newlines_are_single_fields(self):
        # Quoted comma in site_id is one field and round-trips through storage.
        quoted_comma = 'site-a495,comma-现场'
        comma_text = self._csv_text(
            [self._row(quoted_comma)], lineterminator='\r\n')
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=comma_text.encode('utf-8'))
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['imported'], 1)
        self.assertEqual(payload['readings'][0]['site_id'], quoted_comma)
        export_text, _raw = self._export_text(self.cookie_a)
        parsed_export, errors = parse_csv(export_text)
        self.assertEqual(errors, [])
        self.assertEqual(parsed_export[0]['site_id'], quoted_comma)

        # Quoted newline is parsed as ONE CSV record/field (physical lines 2-3
        # produce one row error at row 2), not two records; a following valid
        # row occupies physical row 4 and is rejected atomically by HTTP import
        # because site_id control characters are forbidden.
        multiline = (
            f'"site-a495\nmultiline",{self.measured},500000,185000,4200,50000,,,\r\n')
        valid_after = self._csv_text(
            [self._row('site-a495-after-multiline')], lineterminator='\r\n')
        # valid_after repeats header; strip header for direct combined document.
        valid_row = valid_after.split('\r\n', 1)[1]
        text = HEADER + '\r\n' + multiline + valid_row
        direct_rows, direct_errors = parse_csv(text)
        self.assertEqual([row['site_id'] for row in direct_rows],
                         ['site-a495-after-multiline'])
        self.assertEqual(len(direct_errors), 1)
        self.assertEqual(direct_errors[0]['row'], 2)
        self.assertIn('site_id', ' '.join(direct_errors[0]['errors']))
        self.assertNotIn('different number of fields',
                         ' '.join(direct_errors[0]['errors']))
        status, rejected, headers, raw = self._request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=text.encode('utf-8'))
        self.assertEqual(status, 422, rejected)
        self.assertEqual(rejected['imported'], 0)
        self.assertEqual([item['row'] for item in rejected['row_errors']], [2])
        self._assert_no_secret_or_raw_echo(
            rejected, headers, raw,
            ('site-a495', 'multiline', 'after-multiline'))
        self.assertEqual(
            [item['site_id'] for item in self._readings(self.cookie_a)['items']],
            [quoted_comma])

    def test_oversized_single_field_rejected_per_existing_limits(self):
        # 4097 chars exceeds fuel_ingestion._MAX_FIELD (4096) but is below
        # Python's csv field limit: parser accepts record, validation rejects
        # fixed field-size row error; HTTP import is atomic 422 with no echo.
        oversized = 'x' * 4097
        text = self._csv_text(
            [self._row('site-a495-valid-before'),
             self._row('site-a495-oversized', level=oversized),
             self._row('site-a495-valid-after')],
            lineterminator='\r\n')
        direct_rows, direct_errors = parse_csv(text)
        self.assertEqual([row['site_id'] for row in direct_rows],
                         ['site-a495-valid-before', 'site-a495-valid-after'])
        self.assertEqual(len(direct_errors), 1)
        self.assertEqual(direct_errors[0]['row'], 3)
        self.assertEqual(direct_errors[0]['errors'],
                         ['fuel_level_l must be text of at most 4096 characters',
                          'fuel_level_l is missing'])
        status, rejected, headers, raw = self._request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=text.encode('utf-8'))
        self.assertEqual(status, 422, rejected)
        self.assertEqual(rejected['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(rejected['imported'], 0)
        self.assertEqual([item['row'] for item in rejected['row_errors']], [3])
        self.assertEqual(rejected['row_errors'][0]['errors'],
                         ['fuel_level_l must be text of at most 4096 characters',
                          'fuel_level_l is missing'])
        self.assertLess(len(raw), 4096)
        self._assert_no_secret_or_raw_echo(
            rejected, headers, raw, ('site-a495', oversized))
        self.assertEqual(self._readings(self.cookie_a), {
            'items': [], 'count': 0})
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        # Beyond Python csv's default field limit: parser returns bounded row
        # error, no crash, no partial data.
        huge = 'x' * 140000
        huge_text = (HEADER + '\r\n'
                     + f'{huge},{self.measured},500000,185000,4200,50000,,,\r\n')
        huge_rows, huge_errors = parse_csv(huge_text)
        self.assertEqual(huge_rows, [])
        self.assertEqual(len(huge_errors), 1)
        self.assertIn('field too large', huge_errors[0]['errors'][0])
        self.assertLess(len(repr(huge_errors)), 500)


if __name__ == '__main__':
    unittest.main()
