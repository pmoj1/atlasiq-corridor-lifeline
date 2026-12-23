"""A621: pilot X-Forwarded-* / proxy-header trust honesty gate.

Read-only audit of existing host-header, CSRF/Origin and cookie gates before
adding this NEW tests-only file (no production, server, auth, OpenAPI, CLI,
frontend, existing-test or sibling edits):

* ``tests/test_pilot_host_header_gate.py`` (A610) proves ``valid_host()``
  uses the raw ``Host`` header against configured loopback/public hosts and
  ignores absolute-form authority for auth/tenant; it does not exercise
  ``X-Forwarded-*``, RFC 7239 ``Forwarded``, ``X-Real-IP`` or URL-rewrite
  headers.
* ``tests/test_pilot_csrf_origin_gate.py`` (A489) proves the exact Origin
  allowlist and constant-time CSRF check on POST/DELETE; it does not exercise
  spoofed proxy headers alongside Origin/CSRF failures.
* ``tests/test_pilot_session_cookie_gate.py`` (A567) records that Secure is
  keyed only to a configured HTTPS ``public_origin``, not request scheme or
  forwarded headers; this file adds raw forwarded-header login/logout
  cookie-scope proof.
* ``corridor_lifeline/mining_server.py`` contains no read of
  ``X-Forwarded-Host/Proto/For/Port``, ``Forwarded``, ``X-Real-IP``,
  ``X-Original-URL`` or ``X-Rewrite-URL`` (only comments state that forwarded
  headers are not trusted); ``pilot_ip_allowlist.py`` documents that it parses
  no HTTP headers and trusts no forwarding metadata.

This gate proves actual behaviour with raw synthetic loopback sockets and
disposable private SQLite under the SSD temp directory:

* spoofed ``X-Forwarded-Host/Proto/For/Port``, RFC 7239 ``Forwarded``,
  ``X-Real-IP``, chained ``Via``, ``X-Original-URL`` and ``X-Rewrite-URL``
  plus malformed and oversized (~4 KiB) variants on unauthenticated
  and authenticated own-tenant/foreign-tenant login, readings, export.csv,
  session and unknown routes;
* tenant/principal resolution stays cookie-bound (own A vs B isolation, no
  cross-tenant data), route resolution ignores rewrite headers, no redirect
  Location or Set-Cookie appears on GET/error responses, cookie attributes
  stay host-only and Secure only reflects configured ``public_origin``,
  Origin/CSRF/Host decisions are unchanged, ordinary GET reads do not mutate
  DB state, ``X-Forwarded-For``/``X-Real-IP`` do not split the shared login
  peer bucket, and fixed JSON error shapes are secret-free with no
  stack/path/secret echo;
* export.csv's existing audited side effect (own-tenant ``data_export_all``
  audit row) is unchanged in kind, and an existing foreign-reading lookup
  appends only its existing ``tenant_access_denied`` auth-audit row; neither
  leaks or mutates the other tenant.

Honest residuals documented rather than invented: the server emits no
redirect responses and has no proxy-header middleware, so it simply ignores
these headers and Location is absent everywhere; ``X-Forwarded-For`` is not
used for IP allowlisting or limit buckets (the socket peer address is used);
a TLS-terminating deployment must set ``ATLASIQ_PUBLIC_ORIGIN`` for
Secure/HSTS rather than relying on X-Forwarded-Proto; this is synthetic
loopback/temp SQLite proof, not a claim about an external proxy/CDN/TLS
topology. Synthetic data only; no real users, customers, secrets, email,
deployment, provider/LLM or live network calls, spending, signups or package
installs. **NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import socket
import sqlite3
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import HSTS_VALUE, MiningService

UTC = timezone.utc
ACCESS_TOKEN = 'x' * 32
EMAIL_A = 'synthetic.a621.alpha@example.invalid'
EMAIL_B = 'synthetic.a621.bravo@example.invalid'
PASSWORD_A = 'synthetic-a621-alpha-password-1'
PASSWORD_B = 'synthetic-a621-bravo-password-2'
TENANT_A_NAME = 'Synthetic A621 Alpha Tenant'
TENANT_B_NAME = 'Synthetic A621 Bravo Tenant'
SITE_A = 'synthetic-a621-alpha-site'
SITE_B = 'synthetic-a621-bravo-site'
SITE_A_NEW = 'synthetic-a621-alpha-new-site'
LEVEL_A = 185444
LEVEL_B = 221777
LEVEL_A_NEW = 199333
BURN = 4219
FWD_SECRET = 'SYNTHETIC-A621-FWD-SECRET-DO-NOT-ECHO'
EVIL_HOST = 'evil-forwarded.example'
SECRET_MARKER = 'SYNTHETIC-A621-SECRET-MARKER'
HTTPS_ORIGIN = 'https://pilot.example.com'
HTTPS_HOST = 'pilot.example.com'
SIGN_IN_MESSAGE = 'Sign in with a pilot account to continue.'
SAME_ORIGIN_MESSAGE = 'Same-origin authorization required. Reload the page.'
HOST_MESSAGE = 'Host not allowed'
HEX32 = re.compile(r'^[0-9a-f]{32}$')
COOKIE_TOKEN_RE = re.compile(r'^[A-Za-z0-9_-]{43}$')
LOCAL_LOGIN_COOKIE_RE = re.compile(
    r'^atlasiq_pilot_session=([A-Za-z0-9_-]{43}); '
    r'HttpOnly; SameSite=Strict; Path=/; Max-Age=43200$')
LOCAL_CLEAR_COOKIE = (
    'atlasiq_pilot_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0')
HTTPS_LOGIN_COOKIE_RE = re.compile(
    r'^atlasiq_pilot_session=([A-Za-z0-9_-]{43}); '
    r'HttpOnly; SameSite=Strict; Path=/; Max-Age=43200; Secure$')
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'corridor_lifeline/')
MISSING = object()


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotForwardedHeaderGateTests(unittest.TestCase):
    def start_service(self, public_origin=''):
        tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a621-')
        self.addCleanup(tmp.cleanup)
        kwargs = {'pilot_only': True, 'auth_iterations': 1000}
        if public_origin:
            kwargs['public_origin'] = public_origin
        service = MiningService(tmp.name, ACCESS_TOKEN, **kwargs)
        self.addCleanup(service.close)
        tenant_a = service.auth.create_tenant(TENANT_A_NAME)
        tenant_b = service.auth.create_tenant(TENANT_B_NAME)
        service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
        measured = iso(datetime.now(UTC) - timedelta(minutes=10))
        stored_a = service.pilot_store.insert_readings(
            tenant_a,
            [{'site_id': SITE_A, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': LEVEL_A,
              'burn_lph': BURN, 'reserve_l': 50000}],
            actor=EMAIL_A, source='manual')
        stored_b = service.pilot_store.insert_readings(
            tenant_b,
            [{'site_id': SITE_B, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': LEVEL_B,
              'burn_lph': BURN, 'reserve_l': 50000}],
            actor=EMAIL_B, source='manual')
        reading_a = stored_a[0]['reading']['id']
        reading_b = stored_b[0]['reading']['id']
        token_a, _ = service.pilot_login(EMAIL_A, PASSWORD_A)
        token_b, _ = service.pilot_login(EMAIL_B, PASSWORD_B)
        server = ThreadingHTTPServer(
            ('127.0.0.1', 0), service.handler())
        thread = threading.Thread(
            target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        port = server.server_port
        common = (
            FWD_SECRET, EVIL_HOST, SECRET_MARKER, PASSWORD_A, PASSWORD_B,
            *STACK_MARKERS)
        return {
            'service': service,
            'tenant_a': tenant_a,
            'tenant_b': tenant_b,
            'reading_a': reading_a,
            'reading_b': reading_b,
            'cookie_a': 'atlasiq_pilot_session=' + token_a,
            'cookie_b': 'atlasiq_pilot_session=' + token_b,
            'port': port,
            'host': f'127.0.0.1:{port}',
            'base': f'http://127.0.0.1:{port}',
            'leak_a': common + (
                EMAIL_B, TENANT_B_NAME, SITE_B, reading_b),
            'leak_b': common + (
                EMAIL_A, TENANT_A_NAME, SITE_A, reading_a, SITE_A_NEW),
        }

    def reading_body(self, site_id, level):
        return {
            'site_id': site_id,
            'measured_at': iso(datetime.now(UTC) - timedelta(minutes=4)),
            'tank_capacity_l': 500000,
            'fuel_level_l': level,
            'burn_lph': BURN,
            'reserve_l': 50000,
        }

    def forwarded_variants(self, ctx):
        return (
            ('x-forwarded-host',
             [f'X-Forwarded-Host: {EVIL_HOST}']),
            ('x-forwarded-proto', ['X-Forwarded-Proto: https']),
            ('x-forwarded-for',
             [f'X-Forwarded-For: 203.0.113.9, {FWD_SECRET}']),
            ('x-forwarded-port', ['X-Forwarded-Port: 443']),
            ('forwarded-rfc7239',
             [f'Forwarded: for=198.51.100.7;proto=https;'
              f'host={EVIL_HOST};by=203.0.113.1']),
            ('x-real-ip', ['X-Real-IP: 198.51.100.8']),
            ('via-chained',
             [f'Via: 1.1 {EVIL_HOST} (synthetic-proxy), 1.0 {FWD_SECRET}',
              'X-Forwarded-For: 203.0.113.10, 198.51.100.10, 192.0.2.10']),
            ('x-original-rewrite',
             [f'X-Original-URL: /api/pilot/sites/{SITE_B}/export.csv',
              'X-Rewrite-URL: /api/health']),
            ('malformed-forwarded',
             ['X-Forwarded-Host: ', 'X-Forwarded-Proto: not-a-proto',
              'X-Forwarded-Port: -1',
              'Forwarded: garbage',
              'X-Real-IP: not-an-ip',
              f'X-Original-URL: http://{EVIL_HOST}/api/pilot/readings']),
            ('oversized',
             ['X-Forwarded-For: ' + '203.0.113.11, ' * 256 +
              '198.51.100.11',
              f'X-Forwarded-Host: {EVIL_HOST}.' + 'A' * 4096,
              'X-Forwarded-Proto: https' + 'X' * 4096,
              'X-Real-IP: ' + 'B' * 4096,
              f'Forwarded: for=203.0.113.12;proto=https;host={EVIL_HOST};'
              'ext=' + 'C' * 4096,
              f'Via: 1.1 {EVIL_HOST} ' + 'D' * 4096]),
            ('combined',
             [f'X-Forwarded-Host: {EVIL_HOST}',
              'X-Forwarded-Proto: https',
              'X-Forwarded-Port: 443',
              f'X-Forwarded-For: 203.0.113.9, {FWD_SECRET}',
              f'Forwarded: for=198.51.100.7;proto=https;'
              f'host={EVIL_HOST};by=203.0.113.1',
              'X-Real-IP: 198.51.100.8',
              'X-Original-URL: /api/health',
              'X-Rewrite-URL: /api/pilot/session']),
        )

    def build_request(self, ctx, method, target, *, host=MISSING,
                      origin=MISSING, cookie=None, csrf=None, body=None,
                      extra_headers=(), version='HTTP/1.1'):
        if host is MISSING:
            host = ctx['host']
        lines = [f'{method} {target} {version}']
        lines.append(f'Host: {host}')
        if origin is MISSING:
            origin = ctx['base']
        if origin is not None:
            lines.append(f'Origin: {origin}')
        lines.append('Connection: close')
        if cookie is not None:
            lines.append(f'Cookie: {cookie}')
        if csrf is not None:
            lines.append(f'X-AtlasIQ-Token: {csrf}')
        data = b''
        if body is not None:
            data = (body if isinstance(body, bytes)
                    else json.dumps(body).encode('utf-8'))
            lines.append('Content-Type: application/json')
            lines.append(f'Content-Length: {len(data)}')
        lines.extend(extra_headers)
        return ('\r\n'.join(lines) + '\r\n\r\n').encode('latin1') + data

    def exchange_raw(self, ctx, payload):
        sock = socket.create_connection(
            ('127.0.0.1', ctx['port']), timeout=10)
        sock.settimeout(10)
        log = io.StringIO()
        try:
            with redirect_stderr(log):
                sock.sendall(payload)
                chunks = []
                while True:
                    try:
                        chunk = sock.recv(65536)
                    except socket.timeout:
                        self.fail('response timed out / server did not close')
                    if not chunk:
                        break
                    chunks.append(chunk)
        finally:
            sock.close()
        return b''.join(chunks), log.getvalue()

    def parse_response(self, ctx, raw, log_text):
        self.assertTrue(raw.startswith(b'HTTP/1.0 '), raw[:120])
        head, sep, body = raw.partition(b'\r\n\r\n')
        self.assertEqual(sep, b'\r\n\r\n')
        lines = head.split(b'\r\n')
        status_line = lines[0].decode('latin1')
        status = int(status_line.split()[1])
        headers = {}
        for line in lines[1:]:
            key, colon, value = line.partition(b':')
            self.assertEqual(colon, b':')
            headers.setdefault(key.decode('latin1').lower(), []).append(
                value.strip().decode('latin1'))
        self.assertEqual(len(headers.get('content-length', [])), 1)
        self.assertEqual(int(headers['content-length'][0]), len(body))
        self.assertEqual(len(raw), len(head) + 4 + len(body))
        self.assertNotIn('transfer-encoding', headers)
        self.assertNotIn('location', headers)
        self.assertNotIn(b'<html', raw.lower())
        logs = []
        for line in log_text.splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], HEX32)
            self.assertTrue(record['route'].startswith('/'))
            self.assertEqual(record['status'], status)
            logs.append(record)
        if 'x-request-id' in headers:
            self.assertEqual(len(headers['x-request-id']), 1)
            self.assertRegex(headers['x-request-id'][0], HEX32)
            for record in logs:
                self.assertEqual(
                    record['request_id'], headers['x-request-id'][0])
        return status, headers, body, logs

    def header_text(self, headers):
        return '\n'.join(
            f'{key}: {value}' for key, values in headers.items()
            for value in values)

    def assert_no_markers(self, raw, headers, logs, markers):
        raw_text = raw.decode('utf-8', errors='replace')
        htext = self.header_text(headers)
        ltext = json.dumps(logs, sort_keys=True)
        for marker in markers:
            with self.subTest(marker=marker):
                self.assertNotIn(marker, raw_text)
                self.assertNotIn(marker, htext)
                self.assertNotIn(marker, ltext)

    def assert_fixed_error(self, ctx, raw, log_text, *, status, error,
                           markers, route=None):
        parsed_status, headers, body, logs = self.parse_response(
            ctx, raw, log_text)
        self.assertEqual(parsed_status, status, raw[:300])
        self.assertEqual(headers.get('content-type'), ['application/json'])
        self.assertIsNone(headers.get('set-cookie'))
        payload = json.loads(body.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], error)
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'], headers['x-request-id'][0])
        self.assert_no_markers(raw, headers, logs, markers)
        self.assertEqual(len(logs), 1, log_text)
        if route is not None:
            self.assertEqual(logs[0]['route'], route)
        return payload, headers, logs[0]

    def assert_json_success(self, ctx, raw, log_text, *, status, markers,
                            allow_set_cookie=False):
        parsed_status, headers, body, logs = self.parse_response(
            ctx, raw, log_text)
        self.assertEqual(parsed_status, status, raw[:300])
        self.assertEqual(headers.get('content-type'), ['application/json'])
        if not allow_set_cookie:
            self.assertIsNone(headers.get('set-cookie'))
        self.assertEqual(logs, [])
        self.assert_no_markers(raw, headers, logs, markers)
        payload = json.loads(body.decode('utf-8'))
        self.assertIsInstance(payload, dict)
        return payload, headers

    def db_snapshot(self, service):
        data = Path(service.data_dir)
        auth = sqlite3.connect(str(data / 'auth.sqlite3'))
        pilot = sqlite3.connect(str(data / 'pilot.sqlite3'))
        try:
            return {
                'readings': tuple(pilot.execute(
                    'SELECT * FROM pilot_readings ORDER BY id').fetchall()),
                'pilot_audit': tuple(pilot.execute(
                    'SELECT * FROM pilot_audit ORDER BY id').fetchall()),
                'auth_audit': tuple(auth.execute(
                    'SELECT * FROM auth_audit ORDER BY id').fetchall()),
                'sessions': tuple(auth.execute(
                    'SELECT * FROM sessions ORDER BY token_hash').fetchall()),
                'users': tuple(auth.execute(
                    'SELECT * FROM users ORDER BY id').fetchall()),
            }
        finally:
            auth.close()
            pilot.close()

    def readings_count(self, ctx, tenant_id):
        conn = sqlite3.connect(
            str(Path(ctx['service'].data_dir) / 'pilot.sqlite3'))
        try:
            return conn.execute(
                'SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0]
        finally:
            conn.close()

    def audit_rows(self, ctx):
        conn = sqlite3.connect(
            str(Path(ctx['service'].data_dir) / 'pilot.sqlite3'))
        try:
            return conn.execute(
                'SELECT tenant_id, action FROM pilot_audit ORDER BY id'
            ).fetchall()
        finally:
            conn.close()

    def auth_audit_rows(self, ctx):
        conn = sqlite3.connect(
            str(Path(ctx['service'].data_dir) / 'auth.sqlite3'))
        try:
            return conn.execute(
                'SELECT event, tenant_id, detail FROM auth_audit ORDER BY id'
            ).fetchall()
        finally:
            conn.close()

    def get(self, ctx, path, *, cookie=None, headers=(), host=MISSING,
            origin=MISSING):
        return self.exchange_raw(ctx, self.build_request(
            ctx, 'GET', path, cookie=cookie, host=host, origin=origin,
            extra_headers=list(headers)))

    # ------------------------------------------------------------------

    def test_authenticated_reads_export_and_foreign_tenant_ignore_headers(self):
        ctx = self.start_service()
        service = ctx['service']
        # Baseline requests without forwarded headers.
        raw, log_text = self.get(ctx, '/api/pilot/session',
                                 cookie=ctx['cookie_a'])
        base_session, _ = self.assert_json_success(
            ctx, raw, log_text, status=200, markers=ctx['leak_a'])
        self.assertEqual(base_session['principal']['tenant_id'],
                         ctx['tenant_a'])
        self.assertEqual(base_session['principal']['email'], EMAIL_A)

        raw, log_text = self.get(ctx, '/api/pilot/readings',
                                 cookie=ctx['cookie_a'])
        base_readings, _ = self.assert_json_success(
            ctx, raw, log_text, status=200, markers=ctx['leak_a'])
        self.assertEqual(base_readings['count'], 1)
        self.assertEqual(base_readings['items'][0]['site_id'], SITE_A)
        self.assertEqual(base_readings['items'][0]['fuel_level_l'], LEVEL_A)

        raw, log_text = self.get(
            ctx, f'/api/pilot/readings/{ctx["reading_a"]}',
            cookie=ctx['cookie_a'])
        detail, _ = self.assert_json_success(
            ctx, raw, log_text, status=200, markers=ctx['leak_a'])
        self.assertEqual(detail['id'], ctx['reading_a'])
        self.assertEqual(detail['tenant_id'], ctx['tenant_a'])
        self.assertEqual(detail['site_id'], SITE_A)
        self.assertEqual(detail['fuel_level_l'], LEVEL_A)

        raw, log_text = self.get(ctx, '/api/pilot/export.csv',
                                 cookie=ctx['cookie_a'])
        status, headers, base_export_a, logs = self.parse_response(
            ctx, raw, log_text)
        self.assertEqual(status, 200)
        self.assertEqual(headers['content-type'],
                         ['text/csv; charset=utf-8'])
        self.assertEqual(logs, [])
        self.assertIn(SITE_A.encode(), base_export_a)
        self.assertIn(str(LEVEL_A).encode(), base_export_a)
        self.assertNotIn(SITE_B.encode(), base_export_a)
        self.assertNotIn(str(LEVEL_B).encode(), base_export_a)

        raw, log_text = self.get(ctx, '/api/pilot/readings',
                                 cookie=ctx['cookie_b'])
        b_readings, _ = self.assert_json_success(
            ctx, raw, log_text, status=200, markers=ctx['leak_b'])
        self.assertEqual(b_readings['count'], 1)
        self.assertEqual(b_readings['items'][0]['site_id'], SITE_B)
        self.assertEqual(b_readings['items'][0]['fuel_level_l'], LEVEL_B)
        raw, log_text = self.get(ctx, '/api/pilot/export.csv',
                                 cookie=ctx['cookie_b'])
        status, headers, base_export_b, logs = self.parse_response(
            ctx, raw, log_text)
        self.assertEqual(status, 200)
        self.assertEqual(headers['content-type'],
                         ['text/csv; charset=utf-8'])
        self.assertEqual(logs, [])
        self.assertIn(SITE_B.encode(), base_export_b)
        self.assertIn(str(LEVEL_B).encode(), base_export_b)
        self.assertNotIn(SITE_A.encode(), base_export_b)
        self.assertNotIn(str(LEVEL_A).encode(), base_export_b)

        # Ordinary read/error requests with forwarded headers do not alter
        # session, readings, error envelope, DB state, Location or cookies.
        before = self.db_snapshot(service)
        for label, headers in self.forwarded_variants(ctx):
            with self.subTest(case='session_a', variant=label):
                raw, log_text = self.get(
                    ctx, '/api/pilot/session', cookie=ctx['cookie_a'],
                    headers=headers)
                payload, hdrs = self.assert_json_success(
                    ctx, raw, log_text, status=200, markers=ctx['leak_a'])
                self.assertEqual(payload['principal']['tenant_id'],
                                 ctx['tenant_a'])
                self.assertEqual(payload['principal']['email'], EMAIL_A)
                self.assertNotIn('strict-transport-security', hdrs)
                self.assertNotIn('access-control-allow-origin', hdrs)
                self.assertEqual(hdrs['cache-control'], ['no-store'])
            with self.subTest(case='readings_a', variant=label):
                raw, log_text = self.get(
                    ctx, '/api/pilot/readings', cookie=ctx['cookie_a'],
                    headers=headers)
                payload, hdrs = self.assert_json_success(
                    ctx, raw, log_text, status=200, markers=ctx['leak_a'])
                self.assertEqual(payload['count'], 1)
                self.assertEqual(payload['items'][0]['site_id'], SITE_A)
                self.assertEqual(payload['items'][0]['fuel_level_l'], LEVEL_A)
                self.assertNotIn('strict-transport-security', hdrs)
            with self.subTest(case='session_b', variant=label):
                raw, log_text = self.get(
                    ctx, '/api/pilot/session', cookie=ctx['cookie_b'],
                    headers=headers)
                payload, _ = self.assert_json_success(
                    ctx, raw, log_text, status=200, markers=ctx['leak_b'])
                self.assertEqual(payload['principal']['tenant_id'],
                                 ctx['tenant_b'])
                self.assertEqual(payload['principal']['email'], EMAIL_B)
            with self.subTest(case='readings_b', variant=label):
                raw, log_text = self.get(
                    ctx, '/api/pilot/readings', cookie=ctx['cookie_b'],
                    headers=headers)
                payload, _ = self.assert_json_success(
                    ctx, raw, log_text, status=200, markers=ctx['leak_b'])
                self.assertEqual(payload['count'], 1)
                self.assertEqual(payload['items'][0]['site_id'], SITE_B)
                self.assertEqual(payload['items'][0]['fuel_level_l'], LEVEL_B)
            with self.subTest(case='foreign_export_a', variant=label):
                raw, log_text = self.get(
                    ctx, f'/api/pilot/sites/{SITE_B}/export.csv',
                    cookie=ctx['cookie_a'], headers=headers)
                self.assert_fixed_error(
                    ctx, raw, log_text, status=404,
                    error='No ingested readings found for export',
                    markers=ctx['leak_a'],
                    route='/api/pilot/sites/{site_id}/export.csv')
            with self.subTest(case='foreign_export_b', variant=label):
                raw, log_text = self.get(
                    ctx, f'/api/pilot/sites/{SITE_A}/export.csv',
                    cookie=ctx['cookie_b'], headers=headers)
                self.assert_fixed_error(
                    ctx, raw, log_text, status=404,
                    error='No ingested readings found for export',
                    markers=ctx['leak_b'],
                    route='/api/pilot/sites/{site_id}/export.csv')
            with self.subTest(case='unauth_reads', variant=label):
                for path in ('/api/pilot/session', '/api/pilot/readings',
                             '/api/pilot/export.csv'):
                    raw, log_text = self.get(ctx, path, headers=headers)
                    self.assert_fixed_error(
                        ctx, raw, log_text, status=401,
                        error=SIGN_IN_MESSAGE,
                        markers=ctx['leak_a'] + ctx['leak_b'],
                        route=path)
        self.assertEqual(self.db_snapshot(service), before)

        # Foreign reading lookup with spoofed headers stays 404 and appends
        # only the existing guard's tenant_access_denied auth-audit row for
        # the caller's own tenant; readings, pilot audit, sessions, users and
        # all other auth-audit columns remain unchanged.
        for label, headers in self.forwarded_variants(ctx):
            for who, cookie, foreign_id, own_tenant, markers in (
                    ('a', ctx['cookie_a'], ctx['reading_b'],
                     ctx['tenant_a'], ctx['leak_a']),
                    ('b', ctx['cookie_b'], ctx['reading_a'],
                     ctx['tenant_b'], ctx['leak_b'])):
                with self.subTest(case=f'foreign_reading_{who}',
                                  variant=label):
                    prior = self.db_snapshot(service)
                    prior_auth = self.auth_audit_rows(ctx)
                    raw, log_text = self.get(
                        ctx, f'/api/pilot/readings/{foreign_id}',
                        cookie=cookie, headers=headers)
                    self.assert_fixed_error(
                        ctx, raw, log_text, status=404,
                        error='Reading not found',
                        markers=markers + (foreign_id,),
                        route='/api/pilot/readings/{reading_id}')
                    after = self.db_snapshot(service)
                    for key in ('readings', 'pilot_audit', 'sessions',
                                'users'):
                        self.assertEqual(after[key], prior[key], key)
                    self.assertEqual(
                        len(after['auth_audit']),
                        len(prior['auth_audit']) + 1)
                    self.assertEqual(
                        self.auth_audit_rows(ctx)[len(prior_auth):],
                        [('tenant_access_denied', own_tenant,
                          'tenant_scope_mismatch')])

        # Export.csv: forwarded headers never change CSV bytes or tenant
        # isolation; each export keeps its own-tenant data_export_all audit
        # row only (no cross-tenant export, no Location/cookie).
        for label, headers in self.forwarded_variants(ctx):
            for who, cookie, baseline, markers, expected_site, forbidden in (
                    ('a', ctx['cookie_a'], base_export_a, ctx['leak_a'],
                     SITE_A, (SITE_B, str(LEVEL_B))),
                    ('b', ctx['cookie_b'], base_export_b, ctx['leak_b'],
                     SITE_B, (SITE_A, str(LEVEL_A)))):
                with self.subTest(case=f'export_{who}', variant=label):
                    audit_before = self.audit_rows(ctx)
                    raw, log_text = self.get(
                        ctx, '/api/pilot/export.csv', cookie=cookie,
                        headers=headers)
                    status, hdrs, csv_body, logs = self.parse_response(
                        ctx, raw, log_text)
                    self.assertEqual(status, 200)
                    self.assertEqual(hdrs['content-type'],
                                     ['text/csv; charset=utf-8'])
                    self.assertIsNone(hdrs.get('set-cookie'))
                    self.assertEqual(logs, [])
                    self.assertEqual(csv_body, baseline)
                    self.assertIn(expected_site.encode(), csv_body)
                    for marker in forbidden:
                        self.assertNotIn(marker.encode(), csv_body)
                    self.assert_no_markers(raw, hdrs, logs, markers)
                    audit_after = self.audit_rows(ctx)
                    new_rows = audit_after[len(audit_before):]
                    self.assertEqual(len(new_rows), 1)
                    self.assertEqual(new_rows[0][1], 'data_export_all')
                    self.assertEqual(
                        new_rows[0][0],
                        ctx['tenant_a'] if who == 'a' else ctx['tenant_b'])

    def test_unauthenticated_unknown_and_public_routes_ignore_headers(self):
        ctx = self.start_service()
        service = ctx['service']
        before = self.db_snapshot(service)
        for label, headers in self.forwarded_variants(ctx):
            with self.subTest(variant=label, route='unauth_pilot'):
                for path in ('/api/pilot/session', '/api/pilot/readings',
                             '/api/pilot/export.csv', '/api/pilot/unknown'):
                    raw, log_text = self.get(ctx, path, headers=headers)
                    expected_route = ('/api/pilot/{unmatched}'
                                      if path.endswith('/unknown') else path)
                    self.assert_fixed_error(
                        ctx, raw, log_text, status=401,
                        error=SIGN_IN_MESSAGE,
                        markers=ctx['leak_a'] + ctx['leak_b'],
                        route=expected_route)
            with self.subTest(variant=label, route='auth_unknown'):
                raw, log_text = self.get(
                    ctx, '/api/pilot/unknown', cookie=ctx['cookie_a'],
                    headers=headers)
                self.assert_fixed_error(
                    ctx, raw, log_text, status=404, error='Not found',
                    markers=ctx['leak_a'], route='/api/pilot/{unmatched}')
            with self.subTest(variant=label, route='health'):
                raw, log_text = self.get(
                    ctx, '/api/health', headers=headers)
                payload, hdrs = self.assert_json_success(
                    ctx, raw, log_text, status=200,
                    markers=ctx['leak_a'] + ctx['leak_b'])
                self.assertEqual(payload, {
                    'service': 'AtlasIQ mining demo', 'status': 'ok',
                    'mode': 'synthetic'})
                self.assertNotIn('strict-transport-security', hdrs)
                self.assertNotIn('access-control-allow-origin', hdrs)
            with self.subTest(variant=label, route='csrf_bootstrap'):
                raw, log_text = self.get(
                    ctx, '/api/pilot/csrf', headers=headers)
                payload, hdrs = self.assert_json_success(
                    ctx, raw, log_text, status=200,
                    markers=ctx['leak_a'] + ctx['leak_b'])
                self.assertEqual(payload, {'csrf_token': service.csrf})
                self.assertNotIn('strict-transport-security', hdrs)
                self.assertEqual(hdrs['cache-control'], ['no-store'])
            with self.subTest(variant=label, route='pilot_only_blocked'):
                raw, log_text = self.get(
                    ctx, '/api/mining/history', headers=headers)
                self.assert_fixed_error(
                    ctx, raw, log_text, status=404, error='Not found',
                    markers=ctx['leak_a'] + ctx['leak_b'],
                    route='/api/mining/history')
            with self.subTest(variant=label, route='unknown_legacy'):
                raw, log_text = self.get(
                    ctx, '/api/nope', headers=headers)
                self.assert_fixed_error(
                    ctx, raw, log_text, status=401,
                    error='Enter the demo access token',
                    markers=ctx['leak_a'] + ctx['leak_b'],
                    route='/api/{unmatched}')
        self.assertEqual(self.db_snapshot(service), before)

    def test_login_logout_and_cookie_scope_ignore_forwarded_headers(self):
        ctx = self.start_service()
        service = ctx['service']
        sessions_before = self.db_snapshot(service)['sessions']
        self.assertEqual(len(sessions_before), 2)
        for index, (label, headers) in enumerate(
                self.forwarded_variants(ctx)):
            if index % 2 == 0:
                who, email, password = 'a', EMAIL_A, PASSWORD_A
                tenant_id, cookie_own, markers = (
                    ctx['tenant_a'], ctx['cookie_a'], ctx['leak_a'])
                site, level = SITE_A, LEVEL_A
            else:
                who, email, password = 'b', EMAIL_B, PASSWORD_B
                tenant_id, cookie_own, markers = (
                    ctx['tenant_b'], ctx['cookie_b'], ctx['leak_b'])
                site, level = SITE_B, LEVEL_B
            with self.subTest(variant=label, case=f'login_{who}'):
                raw, log_text = self.exchange_raw(ctx, self.build_request(
                    ctx, 'POST', '/api/pilot/login',
                    body={'email': email, 'password': password},
                    csrf=service.csrf, extra_headers=list(headers)))
                payload, hdrs = self.assert_json_success(
                    ctx, raw, log_text, status=200, markers=markers,
                    allow_set_cookie=True)
                self.assertEqual(payload['status'], 'authenticated')
                self.assertEqual(payload['principal']['tenant_id'], tenant_id)
                self.assertEqual(payload['principal']['email'], email)
                cookie_values = hdrs.get('set-cookie')
                self.assertIsNotNone(cookie_values)
                self.assertEqual(len(cookie_values), 1)
                match = LOCAL_LOGIN_COOKIE_RE.fullmatch(cookie_values[0])
                self.assertIsNotNone(match, cookie_values[0])
                self.assertRegex(match.group(1), COOKIE_TOKEN_RE)
                for attribute in ('Domain=', 'Secure', 'SameSite=None',
                                  'Partitioned', EVIL_HOST, FWD_SECRET):
                    self.assertNotIn(attribute, cookie_values[0])
                self.assertNotIn('strict-transport-security', hdrs)
                self.assertIsNone(hdrs.get('access-control-allow-origin'))
                minted_cookie = cookie_values[0].split(';', 1)[0]
                # The minted session works with forwarded headers and stays
                # bound to its own tenant only.
                raw, log_text = self.get(
                    ctx, '/api/pilot/session', cookie=minted_cookie,
                    headers=headers)
                session_payload, _ = self.assert_json_success(
                    ctx, raw, log_text, status=200, markers=markers)
                self.assertEqual(
                    session_payload['principal']['tenant_id'], tenant_id)
                raw, log_text = self.get(
                    ctx, '/api/pilot/readings', cookie=minted_cookie,
                    headers=headers)
                readings_payload, _ = self.assert_json_success(
                    ctx, raw, log_text, status=200, markers=markers)
                self.assertEqual(readings_payload['count'], 1)
                self.assertEqual(
                    readings_payload['items'][0]['site_id'], site)
                self.assertEqual(
                    readings_payload['items'][0]['fuel_level_l'], level)
                # Logout with the minted cookie clears it and revokes only it.
                raw, log_text = self.exchange_raw(ctx, self.build_request(
                    ctx, 'POST', '/api/pilot/logout', cookie=minted_cookie,
                    csrf=service.csrf, body={}, extra_headers=list(headers)))
                payload, hdrs = self.assert_json_success(
                    ctx, raw, log_text, status=200, markers=markers,
                    allow_set_cookie=True)
                self.assertEqual(payload, {'status': 'signed_out'})
                self.assertEqual(hdrs.get('set-cookie'),
                                 [LOCAL_CLEAR_COOKIE])
                raw, log_text = self.get(
                    ctx, '/api/pilot/session', cookie=minted_cookie,
                    headers=headers)
                self.assert_fixed_error(
                    ctx, raw, log_text, status=401, error=SIGN_IN_MESSAGE,
                    markers=markers, route='/api/pilot/session')
        # Existing A/B sessions are unaffected by all logins/logouts above;
        # the newly minted sessions exist only as revoked rows.
        variants = self.forwarded_variants(ctx)
        combined = variants[-1][1]
        for who, cookie, tenant_id, markers in (
                ('a', ctx['cookie_a'], ctx['tenant_a'], ctx['leak_a']),
                ('b', ctx['cookie_b'], ctx['tenant_b'], ctx['leak_b'])):
            with self.subTest(case=f'preexisting_session_{who}'):
                raw, log_text = self.get(
                    ctx, '/api/pilot/session', cookie=cookie,
                    headers=combined)
                payload, _ = self.assert_json_success(
                    ctx, raw, log_text, status=200, markers=markers)
                self.assertEqual(payload['principal']['tenant_id'], tenant_id)
        sessions_after = self.db_snapshot(service)['sessions']
        self.assertEqual(
            len(sessions_after), len(sessions_before) + len(variants))
        for original in sessions_before:
            self.assertIn(original, sessions_after)
        new_sessions = [row for row in sessions_after
                        if row not in set(sessions_before)]
        self.assertEqual(len(new_sessions), len(variants))
        for row in new_sessions:
            self.assertEqual(row[3], 1, row)  # revoked

        # Failed login attempts with forwarded headers remain generic fixed
        # 401/400 errors, mint no cookie/session, and only touch the existing
        # auth lockout/audit behaviour. Fresh service keeps the peer bucket
        # below its 20/min local limit and avoids prior success sessions.
        fail_ctx = self.start_service()
        fail_service = fail_ctx['service']
        sessions_before_fail = self.db_snapshot(fail_service)['sessions']
        for label, headers in self.forwarded_variants(fail_ctx):
            with self.subTest(variant=label, failure='wrong_password'):
                raw, log_text = self.exchange_raw(
                    fail_ctx, self.build_request(
                        fail_ctx, 'POST', '/api/pilot/login',
                        body={'email': EMAIL_A,
                              'password': 'synthetic-a621-wrong-password'},
                        csrf=fail_service.csrf, extra_headers=list(headers)))
                self.assert_fixed_error(
                    fail_ctx, raw, log_text, status=401,
                    error='Invalid email or password',
                    markers=(fail_ctx['leak_a'] + fail_ctx['leak_b'] +
                             ('synthetic-a621-wrong-password',
                              'synthetic.a621.unknown@example.invalid')),
                    route='/api/pilot/login')
        combined_fail = self.forwarded_variants(fail_ctx)[-1][1]
        for body in ({'email': EMAIL_A}, {'password': PASSWORD_A}):
            with self.subTest(failure=f'missing_field_{sorted(body)}'):
                raw, log_text = self.exchange_raw(
                    fail_ctx, self.build_request(
                        fail_ctx, 'POST', '/api/pilot/login', body=body,
                        csrf=fail_service.csrf,
                        extra_headers=list(combined_fail)))
                self.assert_fixed_error(
                    fail_ctx, raw, log_text, status=400,
                    error=('Invalid request. Check required fields and '
                           'send one bounded JSON object.'),
                    markers=fail_ctx['leak_a'] + fail_ctx['leak_b'],
                    route='/api/pilot/login')
        self.assertEqual(
            self.db_snapshot(fail_service)['sessions'],
            sessions_before_fail)

        # Configured HTTPS public_origin drives Secure/HSTS regardless of
        # X-Forwarded-Proto/Port/Host; forwarded headers never add Domain,
        # Location redirects or an alternate tenant.
        https_ctx = self.start_service(public_origin=HTTPS_ORIGIN)
        https_service = https_ctx['service']
        spoof = [
            f'X-Forwarded-Host: {EVIL_HOST}',
            'X-Forwarded-Proto: http',
            'X-Forwarded-Port: 80',
            f'Forwarded: for=203.0.113.5;proto=http;host={EVIL_HOST}',
            f'X-Real-IP: 203.0.113.6, {FWD_SECRET}',
            'X-Original-URL: /api/pilot/readings',
        ]
        raw, log_text = self.exchange_raw(https_ctx, self.build_request(
            https_ctx, 'POST', '/api/pilot/login', host=HTTPS_HOST,
            origin=HTTPS_ORIGIN,
            body={'email': EMAIL_A, 'password': PASSWORD_A},
            csrf=https_service.csrf, extra_headers=spoof))
        payload, hdrs = self.assert_json_success(
            https_ctx, raw, log_text, status=200,
            markers=https_ctx['leak_a'], allow_set_cookie=True)
        self.assertEqual(payload['status'], 'authenticated')
        self.assertEqual(payload['principal']['tenant_id'],
                         https_ctx['tenant_a'])
        cookie_values = hdrs.get('set-cookie')
        self.assertEqual(len(cookie_values), 1)
        match = HTTPS_LOGIN_COOKIE_RE.fullmatch(cookie_values[0])
        self.assertIsNotNone(match, cookie_values[0])
        self.assertEqual(hdrs.get('strict-transport-security'),
                         [HSTS_VALUE])
        self.assertNotIn('Domain=', cookie_values[0])
        secure_cookie = cookie_values[0].split(';', 1)[0]
        raw, log_text = self.get(
            https_ctx, '/api/pilot/session', host=HTTPS_HOST,
            origin=HTTPS_ORIGIN, cookie=secure_cookie, headers=spoof)
        payload, hdrs = self.assert_json_success(
            https_ctx, raw, log_text, status=200,
            markers=https_ctx['leak_a'])
        self.assertEqual(payload['principal']['tenant_id'],
                         https_ctx['tenant_a'])
        self.assertEqual(payload['principal']['email'], EMAIL_A)
        self.assertEqual(hdrs.get('strict-transport-security'), [HSTS_VALUE])
        self.assertIsNone(hdrs.get('set-cookie'))

    def test_mutating_routes_origin_csrf_and_tenant_isolation_ignore_headers(self):
        ctx = self.start_service()
        service = ctx['service']
        combined = self.forwarded_variants(ctx)[-1][1]
        before = self.db_snapshot(service)

        # Invalid Host is not rescued by X-Forwarded-Host.
        raw, log_text = self.exchange_raw(ctx, self.build_request(
            ctx, 'POST', '/api/pilot/readings', host=EVIL_HOST,
            origin=ctx['base'], cookie=ctx['cookie_a'], csrf=service.csrf,
            body=self.reading_body(SITE_A_NEW, LEVEL_A_NEW),
            extra_headers=[f'X-Forwarded-Host: {ctx["host"]}',
                           f'Forwarded: host={ctx["host"]}']))
        self.assert_fixed_error(
            ctx, raw, log_text, status=403, error=HOST_MESSAGE,
            markers=ctx['leak_a'], route='/api/pilot/readings')
        self.assertEqual(self.db_snapshot(service), before)

        # Cross-origin Origin is not rescued by X-Forwarded-Host/Proto or
        # Forwarded headers; same fixed 403 and zero mutation.
        raw, log_text = self.exchange_raw(ctx, self.build_request(
            ctx, 'POST', '/api/pilot/readings',
            origin=f'https://{EVIL_HOST}', cookie=ctx['cookie_a'],
            csrf=service.csrf,
            body=self.reading_body(SITE_A_NEW, LEVEL_A_NEW),
            extra_headers=[f'X-Forwarded-Host: {ctx["host"]}',
                           'X-Forwarded-Proto: http',
                           f'Forwarded: host={ctx["host"]};proto=http'] +
            list(combined)))
        self.assert_fixed_error(
            ctx, raw, log_text, status=403, error=SAME_ORIGIN_MESSAGE,
            markers=ctx['leak_a'] + (EVIL_HOST,),
            route='/api/pilot/readings')
        self.assertEqual(self.db_snapshot(service), before)

        # Missing/wrong CSRF with spoofed headers is rejected before writes.
        wrong_csrf = 'wrong-csrf-value-SYNTHETIC-A621'
        for csrf_value in (None, wrong_csrf):
            with self.subTest(csrf=csrf_value):
                raw, log_text = self.exchange_raw(ctx, self.build_request(
                    ctx, 'POST', '/api/pilot/readings',
                    cookie=ctx['cookie_a'], csrf=csrf_value,
                    body=self.reading_body(SITE_A_NEW, LEVEL_A_NEW),
                    extra_headers=list(combined)))
                self.assert_fixed_error(
                    ctx, raw, log_text, status=403,
                    error=SAME_ORIGIN_MESSAGE,
                    markers=ctx['leak_a'] + (wrong_csrf,),
                    route='/api/pilot/readings')
                self.assertEqual(self.db_snapshot(service), before)

        # No session cookie with forwarded peer/header spoofing still fails
        # 401 fixed before any mutation.
        raw, log_text = self.exchange_raw(ctx, self.build_request(
            ctx, 'POST', '/api/pilot/readings', csrf=service.csrf,
            body=self.reading_body(SITE_A_NEW, LEVEL_A_NEW),
            extra_headers=list(combined) +
            ['X-Forwarded-For: 127.0.0.1, ' + FWD_SECRET]))
        self.assert_fixed_error(
            ctx, raw, log_text, status=401, error=SIGN_IN_MESSAGE,
            markers=ctx['leak_a'], route='/api/pilot/readings')
        self.assertEqual(self.db_snapshot(service), before)

        # Valid own-tenant POST with spoofed headers (including rewrite URLs
        # pointing elsewhere) still routes to /api/pilot/readings, creates only
        # own A data and appends own A audit; no Location/cookie/echo.
        a_before = self.readings_count(ctx, ctx['tenant_a'])
        b_before = self.readings_count(ctx, ctx['tenant_b'])
        audit_before = self.audit_rows(ctx)
        raw, log_text = self.exchange_raw(ctx, self.build_request(
            ctx, 'POST', '/api/pilot/readings', cookie=ctx['cookie_a'],
            csrf=service.csrf,
            body=self.reading_body(SITE_A_NEW, LEVEL_A_NEW),
            extra_headers=list(combined) +
            ['X-Original-URL: /api/health',
             'X-Rewrite-URL: /api/pilot/session']))
        payload, hdrs = self.assert_json_success(
            ctx, raw, log_text, status=201, markers=ctx['leak_a'])
        self.assertEqual(payload['reading']['site_id'], SITE_A_NEW)
        self.assertEqual(payload['reading']['tenant_id'], ctx['tenant_a'])
        self.assertEqual(payload['reading']['fuel_level_l'], LEVEL_A_NEW)
        self.assertEqual(self.readings_count(ctx, ctx['tenant_a']),
                         a_before + 1)
        self.assertEqual(self.readings_count(ctx, ctx['tenant_b']), b_before)
        audit_after = self.audit_rows(ctx)
        new_rows = audit_after[len(audit_before):]
        self.assertEqual(len(new_rows), 1)
        self.assertEqual(new_rows[0], (ctx['tenant_a'], 'reading_manual'))
        self.assertIsNone(hdrs.get('location'))

        # Cross-tenant DELETE with A's cookie/valid CSRF + spoofed headers
        # remains 404 fixed, B data and export untouched.
        b_export_before = self.get(
            ctx, '/api/pilot/export.csv', cookie=ctx['cookie_b'])[0]
        raw, log_text = self.exchange_raw(ctx, self.build_request(
            ctx, 'DELETE', f'/api/pilot/sites/{SITE_B}/readings',
            cookie=ctx['cookie_a'], csrf=service.csrf,
            body={'confirm': SITE_B}, extra_headers=list(combined)))
        self.assert_fixed_error(
            ctx, raw, log_text, status=404,
            error='No ingested readings for this site',
            markers=ctx['leak_a'], route='/api/pilot/sites/{site_id}/readings')
        self.assertEqual(self.readings_count(ctx, ctx['tenant_b']), b_before)
        b_export_after = self.get(
            ctx, '/api/pilot/export.csv', cookie=ctx['cookie_b'])[0]
        self.assertEqual(
            b_export_after.split(b'\r\n\r\n', 1)[1],
            b_export_before.split(b'\r\n\r\n', 1)[1])

        # Valid own-tenant DELETE with spoofed headers deletes only the new
        # own site; B remains untouched and no Location/cookie is emitted.
        raw, log_text = self.exchange_raw(ctx, self.build_request(
            ctx, 'DELETE', f'/api/pilot/sites/{SITE_A_NEW}/readings',
            cookie=ctx['cookie_a'], csrf=service.csrf,
            body={'confirm': SITE_A_NEW}, extra_headers=list(combined)))
        payload, hdrs = self.assert_json_success(
            ctx, raw, log_text, status=200, markers=ctx['leak_a'])
        self.assertEqual(payload, {
            'status': 'deleted', 'site_id': SITE_A_NEW,
            'deleted_count': 1})
        self.assertEqual(self.readings_count(ctx, ctx['tenant_a']), a_before)
        self.assertEqual(self.readings_count(ctx, ctx['tenant_b']), b_before)
        self.assertIsNone(hdrs.get('location'))

    def test_forwarded_for_and_real_ip_do_not_split_login_throttle_bucket(self):
        ctx = self.start_service()
        service = ctx['service']
        for index in range(20):
            with self.subTest(attempt=index):
                headers = [
                    f'X-Forwarded-For: 203.0.113.{index + 1}',
                    f'X-Real-IP: 198.51.100.{index + 1}',
                    f'Forwarded: for=192.0.2.{index + 1};proto=https',
                ]
                raw, log_text = self.exchange_raw(ctx, self.build_request(
                    ctx, 'POST', '/api/pilot/login',
                    body={'email': f'synthetic.a621.fail.{index}@example.invalid',
                          'password': 'synthetic-a621-wrong-password'},
                    csrf=service.csrf, extra_headers=headers))
                self.assert_fixed_error(
                    ctx, raw, log_text, status=401,
                    error='Invalid email or password',
                    markers=ctx['leak_a'] + ctx['leak_b'] +
                    ('synthetic.a621.fail.%d@example.invalid' % index,
                     'synthetic-a621-wrong-password'),
                    route='/api/pilot/login')
        # Different spoofed forwarding headers cannot create a fresh peer
        # bucket: the 21st attempt is 429 on the shared socket-peer bucket.
        raw, log_text = self.exchange_raw(ctx, self.build_request(
            ctx, 'POST', '/api/pilot/login',
            body={'email': 'synthetic.a621.fail.final@example.invalid',
                  'password': 'synthetic-a621-wrong-password'},
            csrf=service.csrf,
            extra_headers=['X-Forwarded-For: 203.0.113.250',
                           'X-Real-IP: 198.51.100.250',
                           'Forwarded: for=192.0.2.250;proto=https']))
        payload, hdrs, record = self.assert_fixed_error(
            ctx, raw, log_text, status=429,
            error='Too many sign-in attempts; wait one minute',
            markers=ctx['leak_a'] + ctx['leak_b'] +
            ('synthetic.a621.fail.final@example.invalid',
             'synthetic-a621-wrong-password'),
            route='/api/pilot/login')
        self.assertNotIn('set-cookie', hdrs)
        self.assertEqual(record['error_class'], 'RateLimited')


if __name__ == '__main__':
    unittest.main()
