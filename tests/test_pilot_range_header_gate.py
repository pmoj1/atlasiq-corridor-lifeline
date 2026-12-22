"""A614: pilot Range-header honesty gate.

Audit first (read-only): ``mining_server.Handler`` never reads ``Range`` or
``If-Range``, emits no ``Accept-Ranges``/``Content-Range``/``ETag``/
``Last-Modified`` headers, and always sends one full Content-Length-framed
response body. Existing ``tests/test_pilot_conditional_request_gate.py``
covers If-None-Match/If-Modified-Since validators; this lane covers only
Range/If-Range on pilot read, export, page and mutation routes.

This gate proves actual behaviour with synthetic local loopback requests:
full-body 200 (never 206 partial/416), honest absence of Content-Range/
Accept-Ranges, malformed/multi-range ignored, no auth bypass or cross-tenant
data leak through range probing, and no Range/If-Range value echoed in
response bodies/headers/structured logs. Any limitation (no Range support at
all) is documented honestly in DONE; no backend edits here. Synthetic temp SSD
SQLite + loopback only; no real users, customers, secrets, provider/LLM
calls, deployment, package installs or live network.
**NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import http.client
import io
import json
import re
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
EMAIL_A = 'synthetic.a614.alpha@example.invalid'
EMAIL_B = 'synthetic.a614.bravo@example.invalid'
PASSWORD_A = 'synthetic-a614-alpha-password-1'
PASSWORD_B = 'synthetic-a614-bravo-password-2'
SITE_A = 'synthetic-a614-alpha-site'
SITE_B = 'synthetic-a614-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A614-SECRET-MARKER'
RANGE_MARKER = 'SYNTHETIC-A614-RANGE-MARKER'
IF_RANGE_MARKER = 'SYNTHETIC-A614-IF-RANGE-MARKER'
SECRET_PATH = '/synthetic/a614/private-range.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError')
HEX32 = re.compile(r'^[0-9a-f]{32}$')


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotRangeHeaderGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a614-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A614 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A614 Bravo')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        measured = iso(datetime.now(UTC) - timedelta(minutes=10))
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [{'site_id': SITE_A, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': 181000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [{'site_id': SITE_B, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': 219000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_B, source='manual')
        cls.reading_a = stored_a[0]['reading']['id']
        cls.reading_b = stored_b[0]['reading']['id']
        cls.token_a, _ = cls.service.pilot_login(EMAIL_A, PASSWORD_A)
        cls.token_b, _ = cls.service.pilot_login(EMAIL_B, PASSWORD_B)
        cls.cookie_a = 'atlasiq_pilot_session=' + cls.token_a
        cls.cookie_b = 'atlasiq_pilot_session=' + cls.token_b
        cls.universal = (
            PASSWORD_A, PASSWORD_B, cls.token_a, cls.token_b,
            SECRET_MARKER, RANGE_MARKER, IF_RANGE_MARKER,
            SECRET_PATH, SQL_MARKER, *STACK_MARKERS,
        )
        cls.bravo_markers = (
            EMAIL_B, SITE_B, cls.reading_b, cls.tenant_b,
        )
        cls.alpha_markers = (
            EMAIL_A, SITE_A, cls.reading_a, cls.tenant_a,
        )
        cls.pilot_db = str(Path(cls.tmp.name) / 'pilot.sqlite3')
        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

        def stop():
            cls.server.shutdown()
            cls.server.server_close()
            cls.thread.join(timeout=5)

        cls.addClassCleanup(stop)
        cls.port = cls.server.server_port
        cls.base = f'http://127.0.0.1:{cls.port}'

    def readings_count(self, tenant_id):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return conn.execute(
                'SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0]
        finally:
            conn.close()

    def audit_count(self):
        conn = sqlite3.connect(self.pilot_db)
        try:
            return conn.execute(
                'SELECT COUNT(*) FROM pilot_audit').fetchone()[0]
        finally:
            conn.close()

    def latest_audit_tenant(self):
        conn = sqlite3.connect(self.pilot_db)
        try:
            row = conn.execute(
                'SELECT tenant_id FROM pilot_audit ORDER BY id DESC LIMIT 1'
            ).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def reading_body(self, site_id, fuel_level):
        return {
            'site_id': site_id,
            'measured_at': iso(datetime.now(UTC) - timedelta(minutes=4)),
            'tank_capacity_l': 500000,
            'fuel_level_l': fuel_level,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def request(self, method, path, *, cookie=None, headers=None, body=None,
                csrf=False):
        request_headers = {
            'Origin': self.base,
            'Connection': 'close',
        }
        if cookie:
            request_headers['Cookie'] = cookie
        if csrf:
            request_headers['X-AtlasIQ-Token'] = self.service.csrf
        request_headers.update(headers or {})
        data = None
        if body is not None:
            data = (body if isinstance(body, bytes)
                    else json.dumps(body).encode('utf-8'))
            request_headers.setdefault('Content-Type', 'application/json')
        log = io.StringIO()
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
        try:
            with redirect_stderr(log):
                conn.request(method, path, body=data,
                             headers=request_headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                response_headers = response.headers
        finally:
            conn.close()
        return status, response_headers, raw, log.getvalue()

    def range_variants(self):
        return (
            ('single_prefix', {'Range': 'bytes=0-9'}),
            ('single_zero', {'Range': 'bytes=0-0'}),
            ('single_open_end', {'Range': 'bytes=5-'}),
            ('single_suffix', {'Range': 'bytes=-10'}),
            ('full_range', {'Range': 'bytes=0-999999'}),
            ('beyond_end', {'Range': 'bytes=999999-'}),
            ('multi_range', {'Range': 'bytes=0-1,4-5'}),
            ('multi_range_reversed', {'Range': 'bytes=4-5,0-1'}),
            ('multi_range_three', {'Range': 'bytes=0-0, 2-3, -4'}),
            ('malformed_unit', {'Range': 'items=0-1'}),
            ('malformed_syntax', {'Range': 'bytes=abc-def'}),
            ('malformed_no_equals', {'Range': 'bytes 0-9'}),
            ('malformed_negative', {'Range': 'bytes=-'}),
            ('malformed_order', {'Range': 'bytes=10-5'}),
            ('malformed_secret', {'Range': f'bytes={RANGE_MARKER}'}),
            ('empty_range', {'Range': ''}),
            ('if_range_etag', {'If-Range': '"synthetic-a614-etag"'}),
            ('if_range_weak_etag', {'If-Range': 'W/"synthetic-a614-etag"'}),
            ('if_range_date', {'If-Range': 'Mon, 01 Jan 2001 00:00:00 GMT'}),
            ('if_range_star', {'If-Range': '*'}),
            ('if_range_secret', {'If-Range': f'{IF_RANGE_MARKER} bad'}),
            ('range_and_if_range_etag', {
                'Range': 'bytes=0-9',
                'If-Range': '"synthetic-a614-etag"'}),
            ('range_and_if_range_date', {
                'Range': 'bytes=10-19',
                'If-Range': 'Mon, 01 Jan 2001 00:00:00 GMT'}),
            ('range_and_if_range_secret', {
                'Range': 'bytes=0-9',
                'If-Range': f'{IF_RANGE_MARKER} bad'}),
            ('multi_range_and_if_range', {
                'Range': 'bytes=0-1,4-5',
                'If-Range': '"synthetic-a614-etag"'}),
        )

    def header_text(self, headers):
        return '\n'.join(f'{key}: {value}' for key, value in headers.items())

    def assert_no_range_leak(self, raw, headers, log_text, markers):
        header_text = self.header_text(headers)
        raw_text = raw.decode('utf-8', errors='replace')
        for marker in (*self.universal, *markers):
            self.assertNotIn(marker, raw_text, marker)
            self.assertNotIn(marker, header_text, marker)
            self.assertNotIn(marker, log_text, marker)

    def assert_no_range_headers(self, headers):
        self.assertIsNone(headers.get_all('Accept-Ranges'))
        self.assertIsNone(headers.get('Accept-Ranges'))
        self.assertIsNone(headers.get_all('Content-Range'))
        self.assertIsNone(headers.get('Content-Range'))
        self.assertIsNone(headers.get_all('ETag'))
        self.assertIsNone(headers.get('ETag'))
        self.assertIsNone(headers.get_all('Last-Modified'))
        self.assertIsNone(headers.get('Last-Modified'))
        self.assertNotIn('multipart/byteranges',
                         (headers.get('Content-Type') or '').lower())
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertIsNone(headers.get('Location'))

    def assert_full_body(self, response, baseline, markers):
        status, headers, raw, log_text = response
        bstatus, bheaders, braw, blog = baseline
        self.assertEqual(bstatus, 200)
        self.assertEqual(blog, '')
        self.assertEqual(status, 200, raw[:300])
        self.assertEqual(raw, braw)
        self.assertEqual(headers.get_all('Content-Type'),
                         bheaders.get_all('Content-Type'))
        self.assertEqual(headers.get_all('Cache-Control'), ['no-store'])
        self.assertEqual(len(headers.get_all('Content-Length') or []), 1)
        self.assertEqual(int(headers['Content-Length']), len(raw))
        self.assert_no_range_headers(headers)
        self.assertEqual(log_text, '')
        self.assert_no_range_leak(raw, headers, log_text, markers)

    def assert_fixed_error(self, response, *, status, error, markers):
        actual, headers, raw, log_text = response
        self.assertEqual(actual, status, raw[:300])
        self.assertEqual(headers.get_all('Content-Type'),
                         ['application/json'])
        self.assertEqual(len(headers.get_all('Content-Length') or []), 1)
        self.assertEqual(int(headers['Content-Length']), len(raw))
        self.assert_no_range_headers(headers)
        self.assertNotIn(b'<html', raw.lower())
        payload = json.loads(raw.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], error)
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'],
                         headers.get('X-Request-ID'))
        self.assert_no_range_leak(raw, headers, log_text, markers)
        log_lines = [line for line in log_text.splitlines() if line.strip()]
        self.assertEqual(len(log_lines), 1, log_text)
        record = json.loads(log_lines[0])
        self.assertEqual(set(record), {
            'request_id', 'route', 'status', 'error_class'})
        self.assertEqual(record['status'], status)
        self.assertRegex(record['request_id'], HEX32)
        self.assertTrue(record['route'].startswith('/'))
        return payload

    def test_authenticated_pilot_get_routes_ignore_range_and_if_range(self):
        routes = (
            ('/api/pilot/session', 'application/json', self.universal + self.bravo_markers),
            ('/api/pilot/readings', 'application/json', self.universal + self.bravo_markers),
            (f'/api/pilot/readings/{self.reading_a}', 'application/json',
             self.universal + self.bravo_markers),
            ('/api/pilot/sites', 'application/json', self.universal + self.bravo_markers),
            ('/api/pilot/export.csv', 'text/csv; charset=utf-8',
             self.universal + self.bravo_markers),
            ('/pilot', 'text/html; charset=utf-8', self.universal),
        )
        baselines = {}
        for path, content_type, markers in routes:
            with self.subTest(route=path, case='baseline'):
                baseline = self.request('GET', path, cookie=self.cookie_a)
                self.assertEqual(baseline[0], 200)
                self.assertEqual(baseline[1].get('Content-Type'),
                                 content_type)
                self.assertEqual(baseline[3], '')
                self.assertEqual(baseline[1].get_all('Cache-Control'),
                                 ['no-store'])
                self.assert_no_range_headers(baseline[1])
                self.assert_no_range_leak(
                    baseline[2], baseline[1], baseline[3], markers)
                baselines[path] = baseline

        variants = self.range_variants()
        for path, content_type, markers in routes:
            baseline = baselines[path]
            for label, extra in variants:
                with self.subTest(route=path, case=label):
                    response = self.request(
                        'GET', path, cookie=self.cookie_a, headers=extra)
                    self.assert_full_body(
                        response, baseline, self.universal + self.bravo_markers
                        if path != '/pilot' else self.universal)
                    self.assertEqual(response[1].get('Content-Type'),
                                     content_type)

        # Specific semantic checks on the returned full bodies.
        payload = json.loads(baselines['/api/pilot/readings'][2])
        self.assertTrue(payload['items'])
        self.assertTrue(all(item['site_id'] == SITE_A
                            and item['tenant_id'] == self.tenant_a
                            for item in payload['items']))
        self.assertTrue(any(item['id'] == self.reading_a
                            for item in payload['items']))
        self.assertIn(SITE_A, baselines['/api/pilot/export.csv'][2]
                      .decode('utf-8'))
        self.assertNotIn(SITE_B, baselines['/api/pilot/export.csv'][2]
                         .decode('utf-8'))
        self.assertIn(b'<html', baselines['/pilot'][2].lower())

    def test_range_headers_never_bypass_auth_or_leak_other_tenant(self):
        variants = self.range_variants()
        all_tenant_markers = self.alpha_markers + self.bravo_markers
        protected = (
            '/api/pilot/session',
            '/api/pilot/readings',
            f'/api/pilot/readings/{self.reading_a}',
            '/api/pilot/export.csv',
        )
        # Unauthenticated Range/If-Range calls never become 206/partial or
        # reveal data; fixed JSON 401 with no cookies/validators/range headers.
        for path in protected:
            for label, extra in variants:
                with self.subTest(route=path, case=f'unauth_{label}'):
                    self.assert_fixed_error(
                        self.request('GET', path, headers=extra),
                        status=401,
                        error='Sign in with a pilot account to continue.',
                        markers=self.universal + all_tenant_markers)

        invalid_cookie = (
            'atlasiq_pilot_session=synthetic-a614-invalid-session-token')
        for path in ('/api/pilot/session', '/api/pilot/readings',
                     '/api/pilot/export.csv'):
            for label, extra in (
                    ('range', {'Range': 'bytes=0-9'}),
                    ('multi', {'Range': 'bytes=0-1,4-5'}),
                    ('if_range', {'If-Range': '"synthetic-a614-etag"'}),
                    ('combined', {
                        'Range': 'bytes=0-9',
                        'If-Range': '"synthetic-a614-etag"'})):
                with self.subTest(route=path, case=f'invalid_cookie_{label}'):
                    self.assert_fixed_error(
                        self.request('GET', path, cookie=invalid_cookie,
                                     headers=extra),
                        status=401,
                        error='Sign in with a pilot account to continue.',
                        markers=self.universal + all_tenant_markers)

        # Tenant A probing tenant B's reading under every Range variant gets
        # fixed 404 Reading not found, never 206/partial and never B data.
        for label, extra in variants:
            with self.subTest(path='foreign_reading_b', case=label):
                payload = self.assert_fixed_error(
                    self.request(
                        'GET', f'/api/pilot/readings/{self.reading_b}',
                        cookie=self.cookie_a, headers=extra),
                    status=404, error='Reading not found',
                    markers=self.universal + self.bravo_markers)
                self.assertEqual(set(payload), {'error', 'request_id'})

        # Tenant A list with all Range variants plus foreign tenant_id query
        # stays own-tenant A only; full baseline body equality, no B markers.
        baseline_list = self.request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a)
        baseline_list_items = json.loads(baseline_list[2])
        self.assertTrue(all(item['site_id'] == SITE_A
                            and item['tenant_id'] == self.tenant_a
                            for item in baseline_list_items['items']))
        for label, extra in variants:
            with self.subTest(path='list_tenant_a', case=label):
                response = self.request(
                    'GET', '/api/pilot/readings', cookie=self.cookie_a,
                    headers=extra)
                self.assert_full_body(
                    response, baseline_list,
                    self.universal + self.bravo_markers)
                payload = json.loads(response[2])
                self.assertTrue(all(item['site_id'] == SITE_A
                                    and item['tenant_id'] == self.tenant_a
                                    for item in payload['items']))
                self.assertNotIn(SITE_B, response[2].decode('utf-8'))
        for label, extra in (
                ('range_foreign_query', {
                    'Range': 'bytes=0-9',
                    'If-Range': '"synthetic-a614-etag"'}),
                ('multi_foreign_query', {
                    'Range': 'bytes=0-1,4-5'}),
                ('malformed_foreign_query', {
                    'Range': f'bytes={RANGE_MARKER}'})):
            with self.subTest(path='list_tenant_a_foreign_query', case=label):
                response = self.request(
                    'GET', f'/api/pilot/readings?tenant_id={self.tenant_b}',
                    cookie=self.cookie_a, headers=extra)
                self.assert_full_body(
                    response, baseline_list,
                    self.universal + self.bravo_markers)
                self.assertNotIn(SITE_B, response[2].decode('utf-8'))

        # Tenant B's own read/export still works full-body under Range and
        # contains only B data (no A markers).
        for path, markers in (
                (f'/api/pilot/readings/{self.reading_b}',
                 self.universal + self.alpha_markers),
                ('/api/pilot/export.csv',
                 self.universal + self.alpha_markers),
                ('/api/pilot/readings', self.universal + self.alpha_markers),
        ):
            baseline_b = self.request('GET', path, cookie=self.cookie_b)
            self.assertEqual(baseline_b[0], 200)
            for label, extra in (
                    ('range', {'Range': 'bytes=0-9'}),
                    ('multi', {'Range': 'bytes=0-1,4-5'}),
                    ('combined', {
                        'Range': 'bytes=0-9',
                        'If-Range': 'W/"synthetic-a614-etag"'})):
                with self.subTest(path=f'tenant_b_{path}', case=label):
                    response = self.request(
                        'GET', path, cookie=self.cookie_b, headers=extra)
                    self.assert_full_body(response, baseline_b, markers)

    def test_range_headers_on_pilot_mutation_never_partial_or_bypass_csrf(self):
        before_a = self.readings_count(self.tenant_a)
        before_b = self.readings_count(self.tenant_b)
        audit_before = self.audit_count()
        body = self.reading_body(SITE_A, 180888)
        for label, extra in (
                ('range', {'Range': 'bytes=0-9'}),
                ('multi', {'Range': 'bytes=0-1,4-5'}),
                ('if_range', {'If-Range': '"synthetic-a614-etag"'}),
                ('combined', {
                    'Range': 'bytes=0-9',
                    'If-Range': f'{IF_RANGE_MARKER} bad'})):
            with self.subTest(case=label):
                a_mid = self.readings_count(self.tenant_a)
                b_mid = self.readings_count(self.tenant_b)
                audit_mid = self.audit_count()
                status, headers, raw, log_text = self.request(
                    'POST', '/api/pilot/readings', cookie=self.cookie_a,
                    headers=extra, body=body, csrf=True)
                self.assertEqual(status, 201, raw[:300])
                self.assertEqual(headers.get_all('Content-Type'),
                                 ['application/json'])
                self.assertEqual(int(headers['Content-Length']), len(raw))
                self.assert_no_range_headers(headers)
                self.assertEqual(log_text, '')
                self.assert_no_range_leak(
                    raw, headers, log_text,
                    self.universal + self.bravo_markers)
                payload = json.loads(raw.decode('utf-8'))
                self.assertIsInstance(payload, dict)
                self.assertIn('reading', payload)
                self.assertEqual(self.readings_count(self.tenant_a), a_mid + 1)
                self.assertEqual(self.readings_count(self.tenant_b), b_mid)
                self.assertEqual(self.audit_count(), audit_mid + 1)
                self.assertEqual(self.latest_audit_tenant(), self.tenant_a)
        self.assertEqual(self.readings_count(self.tenant_a), before_a + 4)
        self.assertEqual(self.readings_count(self.tenant_b), before_b)
        self.assertEqual(self.audit_count(), audit_before + 4)

        # Range/If-Range without CSRF still fails 403 fixed, zero mutation.
        snapshot_a = self.readings_count(self.tenant_a)
        snapshot_b = self.readings_count(self.tenant_b)
        snapshot_audit = self.audit_count()
        missing_csrf = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            headers={'Range': 'bytes=0-9', 'If-Range': '"x"'},
            body=body, csrf=False)
        self.assert_fixed_error(
            missing_csrf, status=403,
            error='Same-origin authorization required. Reload the page.',
            markers=self.universal + self.bravo_markers)
        self.assertEqual(self.readings_count(self.tenant_a), snapshot_a)
        self.assertEqual(self.readings_count(self.tenant_b), snapshot_b)
        self.assertEqual(self.audit_count(), snapshot_audit)

        # Unauthenticated POST with Range stays 401 fixed, zero mutation.
        unauth = self.request(
            'POST', '/api/pilot/readings', headers={'Range': 'bytes=0-9'},
            body=body, csrf=True)
        self.assert_fixed_error(
            unauth, status=401,
            error='Sign in with a pilot account to continue.',
            markers=self.universal + self.alpha_markers + self.bravo_markers)
        self.assertEqual(self.readings_count(self.tenant_a), snapshot_a)
        self.assertEqual(self.readings_count(self.tenant_b), snapshot_b)
        self.assertEqual(self.audit_count(), snapshot_audit)


if __name__ == '__main__':
    unittest.main()
