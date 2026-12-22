"""A607 (assignment A603) pilot CSV export formula-injection gate.

Read-only audit first of the real ingestion/export path:
- ``fuel_ingestion._text`` strips surrounding whitespace; ``validate_reading``
  rejects ``site_id`` values with length >128, leading formula prefixes
  ``= + - @ '`` or any control character (ord <32 or 127).
- ``fuel_ingestion._spreadsheet_safe`` prefixes a single apostrophe when the
  first visible character after whitespace/control/format prefixes is
  ``= + - @`` or the value contains tab/CR/LF; ``export_csv`` runs every text
  cell through it; values with commas/quotes are CSV-escaped by ``csv``.
- ``pilot_data.PilotStore.export_readings`` is tenant-scoped; HTTP
  ``GET /api/pilot/export.csv`` and ``GET /api/pilot/sites/{site_id}/export.csv``
  require a valid pilot session cookie; no export route is public.

This gate drives synthetic temp SQLite + local in-process loopback through the
real manual/CSV ingestion and authenticated CSV export endpoints. It asserts
only actual behaviour; raw-pipe/residual behaviour and the ingestion rejection
boundary are recorded honestly in DONE instead of editing backend code.
**NOT YET READY FOR PILOTS** retained.
"""
import csv
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import quote

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService

TOKEN = 'x' * 32
PASSWORD = 'Synthetic-A607-Password-1'
EMAIL_A = 'a607.alpha@example.invalid'
EMAIL_B = 'a607.bravo@example.invalid'
SITE_B = 'bravo-only-site-A607'
STACK_MARKERS = ('Traceback', 'File "', 'OperationalError', 'RuntimeError')


def manual_body(site_id, measured_at):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


def csv_row(site_id, measured_at):
    out = io.StringIO()
    csv.writer(out).writerow([
        site_id, measured_at, '500000', '185000', '4200', '50000', '', '', ''])
    return out.getvalue()


def header_get(headers, name):
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


class PilotCsvFormulaInjectionGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a607-')
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            str(self.root), TOKEN, pilot_only=True, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.tenant_a = self.service.auth.create_tenant('Synthetic A607 Alpha')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A607 Bravo')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD, 'admin')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD, 'member')
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, *, cookie='', csrf='', origin=None,
                body=None, raw=None, content_type=None):
        headers = {}
        if origin:
            headers['Origin'] = origin
        if csrf:
            headers['X-AtlasIQ-Token'] = csrf
        if cookie:
            headers['Cookie'] = cookie
        payload = raw
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        if content_type:
            headers['Content-Type'] = content_type
        connection = HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            raw_bytes = response.read()
            status = response.status
            response_headers = dict(response.getheaders())
        finally:
            connection.close()
        raw_text = raw_bytes.decode('utf-8', 'replace')
        content_type_header = header_get(response_headers, 'Content-Type') or ''
        if raw_text and 'json' in content_type_header:
            parsed = json.loads(raw_text)
        else:
            parsed = raw_text
        return status, parsed, response_headers, raw_text

    def login(self, email):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login', csrf=self.service.csrf,
            origin=self.base, body={'email': email, 'password': PASSWORD})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def add_manual(self, cookie, site_id, measured_at):
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/readings', cookie=cookie,
            csrf=self.service.csrf, origin=self.base,
            body=manual_body(site_id, measured_at))
        return status, payload, headers, raw

    def add_csv(self, cookie, rows):
        text = ','.join(TEMPLATE_HEADER) + '\n' + ''.join(
            csv_row(site_id, measured_at) for site_id, measured_at in rows)
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/readings/import', cookie=cookie,
            csrf=self.service.csrf, origin=self.base,
            raw=text.encode('utf-8'), content_type='text/csv; charset=utf-8')
        return status, payload, headers, raw

    def export(self, cookie):
        return self.request('GET', '/api/pilot/export.csv', cookie=cookie)

    def parse_export(self, raw_text):
        reader = csv.reader(io.StringIO(raw_text, newline=''), strict=True)
        rows = list(reader)
        self.assertGreaterEqual(len(rows), 1)
        self.assertEqual(rows[0], TEMPLATE_HEADER)
        for row in rows[1:]:
            self.assertEqual(len(row), len(TEMPLATE_HEADER))
        return rows[1:]

    def assert_no_markers(self, text, *markers):
        for marker in (*markers, PASSWORD, TOKEN, EMAIL_A, EMAIL_B,
                       *STACK_MARKERS):
            self.assertNotIn(marker, text)

    def assert_add_response_clean(self, text, *forbidden):
        for marker in (*forbidden, PASSWORD, TOKEN, *STACK_MARKERS):
            self.assertNotIn(marker, text)

    def test_leading_formula_and_control_site_names_rejected_by_real_ingestion(self):
        cookie_a = self.login(EMAIL_A)
        before_readings = self.service.pilot_store.export_readings(self.tenant_a)
        before_sites = self.service.pilot_store.list_sites(self.tenant_a)
        rejected = (
            '=1+1', '+1+1', '-1+1', '@SUM(1)', '\t=1+1',
            '\r=1+1', '\n=1+1', "'=1+1", ' =1+1', 'site\t=1+1',
        )
        raw_texts = []
        for index, payload in enumerate(rejected):
            status, body, headers, raw = self.add_manual(
                cookie_a, payload, f'2024-01-01T00:{index:02d}:00+00:00')
            self.assertEqual(status, 422, (payload, body))
            self.assertEqual(set(body), {'error', 'errors', 'request_id'})
            self.assertEqual(body['error'], 'Reading validation failed')
            self.assertEqual(body['errors'], [
                'site_id must be at most 128 characters without formula '
                'prefixes or control characters'])
            self.assertEqual(body['request_id'],
                             header_get(headers, 'X-Request-ID'))
            self.assertIsNone(header_get(headers, 'Set-Cookie'))
            self.assertLess(len(raw), 2048)
            self.assert_no_markers(raw, payload)
            raw_texts.append(raw)
        self.assertEqual(
            self.service.pilot_store.export_readings(self.tenant_a),
            before_readings)
        self.assertEqual(
            self.service.pilot_store.list_sites(self.tenant_a), before_sites)

        # Mixed CSV with a valid row plus formula/control site rows is atomic:
        # 422 row_errors and zero rows stored for tenant A.
        csv_payloads = ('=CSV1', '+CSV1', '-CSV1', '@CSV1',
                        '\t=CSV1', '\r=CSV1')
        rows = [('valid-site-A607', '2024-02-01T00:00:00+00:00')]
        rows.extend((payload, '2024-02-01T00:01:00+00:00')
                    for payload in csv_payloads)
        status, body, headers, raw = self.add_csv(cookie_a, rows)
        self.assertEqual(status, 422, body)
        self.assertEqual(set(body), {'error', 'row_errors', 'imported',
                                     'request_id'})
        self.assertEqual(body['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(body['imported'], 0)
        self.assertEqual(len(body['row_errors']), len(csv_payloads))
        for entry in body['row_errors']:
            self.assertEqual(entry['errors'], [
                'site_id must be at most 128 characters without formula '
                'prefixes or control characters'])
        self.assertEqual(body['request_id'],
                         header_get(headers, 'X-Request-ID'))
        self.assertEqual(
            self.service.pilot_store.export_readings(self.tenant_a),
            before_readings)
        self.assertEqual(
            self.service.pilot_store.list_sites(self.tenant_a), before_sites)
        for payload in csv_payloads:
            self.assertNotIn(payload, raw)
            self.assertNotIn(payload, json.dumps(body))
        self.assert_no_markers(raw, *rejected, *csv_payloads)

        # Rejected ingestion audits are generic and secret/formula-free.
        audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertTrue(audit)
        self.assertTrue(all(item['action'] in (
            'reading_rejected', 'csv_import_rejected') for item in audit))
        audit_blob = json.dumps(audit, sort_keys=True)
        for marker in (*rejected, *csv_payloads, PASSWORD, TOKEN, EMAIL_B,
                       *STACK_MARKERS):
            self.assertNotIn(marker, audit_blob)
        self.assertEqual(
            self.service.pilot_store.export_readings(self.tenant_a), [])

    def test_unicode_prefixed_formula_sites_exported_neutralised_valid_csv_isolated(self):
        cookie_a = self.login(EMAIL_A)
        cookie_b = self.login(EMAIL_B)
        # Tenant B has a real ingested row so cross-tenant exclusion is proven.
        status, body, _headers, raw = self.add_manual(
            cookie_b, SITE_B, '2024-01-01T00:00:00+00:00')
        self.assertEqual(status, 201, body)
        self.assert_add_response_clean(raw)

        manual_payloads = (
            '\ufeff=1+1', '\u200b+1+1', '\u200d-SUM(1)',
            '\u2060@SUM(1)', '\u200b=SUM("A1")',
        )
        for index, payload in enumerate(manual_payloads):
            status, body, headers, raw = self.add_manual(
                cookie_a, payload,
                f'2024-03-01T00:{index:02d}:00+00:00')
            self.assertEqual(status, 201, (payload, body))
            self.assertEqual(body['reading']['site_id'], payload)
            self.assertEqual(body['reading']['tenant_id'], self.tenant_a)
            self.assertIsNone(header_get(headers, 'Set-Cookie'))
            self.assert_add_response_clean(raw, SITE_B, SITE_B)

        # CSV import accepts Unicode-prefixed formula names including comma and
        # double-quote CSV escaping cases.
        csv_payloads = (
            ('\ufeff=1,2', '2024-03-01T01:00:00+00:00'),
            ('\u200b=SUM("A1,2")', '2024-03-01T01:01:00+00:00'),
        )
        status, body, _headers, raw = self.add_csv(cookie_a, csv_payloads)
        self.assertEqual(status, 201, body)
        self.assertEqual(body['imported'], 2)
        self.assertEqual(body['row_errors'], [])
        self.assertEqual(set(body['sites']),
                         {payload for payload, _ in csv_payloads})
        self.assert_add_response_clean(raw, SITE_B)

        # Authenticated all-sites export: neutralised leading apostrophe,
        # valid CSV quoting/escaping, no cross-tenant rows, no secrets.
        status, payload, headers, raw = self.export(cookie_a)
        self.assertEqual(status, 200, raw[:200])
        self.assertIn('text/csv', header_get(headers, 'Content-Type') or '')
        self.assertEqual(
            header_get(headers, 'Content-Disposition'),
            'attachment; filename="atlasiq-all-sites-readings.csv"')
        self.assertEqual(header_get(headers, 'Cache-Control'), 'no-store')
        self.assertEqual(header_get(headers, 'X-Content-Type-Options'), 'nosniff')
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        self.assertNotIn(SITE_B, raw)
        self.assertNotIn(EMAIL_B, raw)
        self.assert_no_markers(raw, SITE_B)
        rows = self.parse_export(raw)
        self.assertEqual(len(rows), len(manual_payloads) + len(csv_payloads))
        by_site = {row[0]: row for row in rows}
        for payload in (*manual_payloads,
                        *(payload for payload, _ in csv_payloads)):
            self.assertIn("'" + payload, by_site)
            self.assertNotIn(payload, by_site)
        # Raw CSV contains properly quoted/doubled comma/quote fields.
        self.assertIn("\"'\ufeff=1,2\"", raw)
        self.assertIn("\"'\u200b=SUM(\"\"A1,2\"\")\"", raw)
        self.assertNotIn(SITE_B, raw)

        # Tenant B export sees only its own row; A's rows never appear.
        status, payload, headers, raw_b = self.export(cookie_b)
        self.assertEqual(status, 200, raw_b[:200])
        rows_b = self.parse_export(raw_b)
        self.assertEqual(len(rows_b), 1)
        self.assertEqual(rows_b[0][0], SITE_B)
        self.assertEqual(rows_b[0][1], '2024-01-01T00:00:00+00:00')
        for payload in (*manual_payloads,
                        *(payload for payload, _ in csv_payloads)):
            self.assertNotIn(payload, raw_b)
            self.assertNotIn("'" + payload, raw_b)

        # Single-site export of an accepted Unicode-prefixed formula site is
        # also a valid neutralised CSV and stays tenant-scoped.
        target = '\u200b+1+1'
        status, payload, headers, raw_single = self.request(
            'GET', '/api/pilot/sites/' + quote(target, safe='') + '/export.csv',
            cookie=cookie_a)
        self.assertEqual(status, 200, raw_single[:200])
        rows_single = self.parse_export(raw_single)
        self.assertEqual(len(rows_single), 1)
        self.assertEqual(rows_single[0][0], "'" + target)
        self.assertIn('text/csv', header_get(headers, 'Content-Type') or '')
        self.assertNotIn(SITE_B, raw_single)

        # Export remains authenticated: missing, invalid and shared-demo
        # cookies are 401 fixed errors with no CSV/Set-Cookie/leak.
        status, payload, headers, raw = self.request(
            'GET', '/api/pilot/export.csv')
        self.assertEqual(status, 401, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'],
                         'Sign in with a pilot account to continue.')
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        self.assert_no_markers(raw, SITE_B)
        status, payload, headers, raw = self.request(
            'GET', '/api/pilot/export.csv',
            cookie='atlasiq_pilot_session=invalid-a607')
        self.assertEqual(status, 401, payload)
        self.assertEqual(payload['error'],
                         'Sign in with a pilot account to continue.')
        self.assertIsNone(header_get(headers, 'Set-Cookie'))
        # In pilot_only mode the shared demo login route is blocked 404;
        # a shared-style cookie cannot access the export (401 below).
        status, payload, shared_headers, raw = self.request(
            'POST', '/api/login', csrf=self.service.csrf,
            origin=self.base, body={'token': TOKEN})
        self.assertEqual(status, 404, payload)
        self.assertIsNone(header_get(shared_headers, 'Set-Cookie'))
        self.assertNotIn('site_id,', raw)
        status, payload, headers, raw = self.request(
            'GET', '/api/pilot/sites/' + quote(target, safe='')
            + '/export.csv')
        self.assertEqual(status, 401, payload)
        self.assertNotIn('site_id,', raw)

        # Export audit entries stay tenant-scoped and formula/secret-free.
        audit_a = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        audit_b = self.service.pilot_store.list_audit(self.tenant_b, limit=500)
        self.assertTrue(any(item['action'] == 'data_export_all'
                            for item in audit_a))
        self.assertTrue(any(item['action'] == 'data_export_all'
                            for item in audit_b))
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in audit_a))
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in audit_b))
        for item in audit_a + audit_b:
            self.assertNotIn("'" + manual_payloads[0], json.dumps(item))
            self.assertNotIn(manual_payloads[0], json.dumps(item))

    def test_pipe_prefixed_site_names_accepted_and_exported_raw_as_residual(self):
        cookie_a = self.login(EMAIL_A)
        pipe_payloads = ('|SUM(1)', 'pipe|calc', '|+cmd', '|@SUM(A1)')
        for index, payload in enumerate(pipe_payloads):
            status, body, headers, raw = self.add_manual(
                cookie_a, payload,
                f'2024-04-01T00:{index:02d}:00+00:00')
            self.assertEqual(status, 201, (payload, body))
            self.assertEqual(body['reading']['site_id'], payload)
            self.assertEqual(body['reading']['tenant_id'], self.tenant_a)
            self.assert_add_response_clean(raw)
        status, payload, headers, raw = self.export(cookie_a)
        self.assertEqual(status, 200, raw[:200])
        rows = self.parse_export(raw)
        self.assertEqual(len(rows), len(pipe_payloads))
        sites = [row[0] for row in rows]
        # Actual behaviour: pipe-prefixed/containing values are accepted at
        # ingestion and exported raw with no apostrophe neutralisation.
        self.assertEqual(set(sites), set(pipe_payloads))
        self.assertTrue(all(not site.startswith("'") for site in sites))
        for site in sites:
            self.assertIn(site, raw)
            self.assertNotIn("'" + site, raw)
        self.assertNotIn(PASSWORD, raw)
        self.assertNotIn(TOKEN, raw)
        self.assertNotIn(EMAIL_A, raw)
        self.assertNotIn(EMAIL_B, raw)


if __name__ == '__main__':
    unittest.main()
