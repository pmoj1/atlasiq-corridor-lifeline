"""A27 focused hardening tests closing the remaining A21 security-review P2s.

Covers: pilot-only gate order/path variants/unsupported methods + cloud wrapper
(P2-1), raw-socket malformed parse regression (P2-2), per-tenant quotas/caps and
missing-vs-foreign audit (P2-5), hybrid login limits + PBKDF2 outside write
lock (P2-6), private files/dirs/symlink refusal (P2-7), audit hash chain and
redacted rejected-write audit (P2-8), duplicate/malformed cookie rejection and
the documented legacy cookie-name resolver (P2-9). Synthetic/local data only.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from corridor_lifeline import fuel_ingestion, pilot_admin, tenant_auth
from corridor_lifeline.cloud_server import CloudConfig, _cloud_handler
from corridor_lifeline.mining_server import MiningService, parse_unique_cookies
from corridor_lifeline.pilot_data import PilotQuotaExceeded, PilotStore
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore, prepare_private_directory

TOKEN = 'x' * 32
PASSWORD = 'correct-horse-A27'
SECRET = 'SECRET-A27-VALUE-9f3b'
PUBLIC_HOST = 'pilot.example.test'
PUBLIC_ORIGIN = 'https://pilot.example.test'


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def reading(site_id='site-a', level=185000, measured_at=None):
    return {
        'site_id': site_id, 'measured_at': measured_at or now_iso(),
        'tank_capacity_l': 500000, 'fuel_level_l': level,
        'burn_lph': 4200, 'reserve_l': 50000,
    }


def csv_text(rows):
    lines = [','.join(fuel_ingestion.TEMPLATE_HEADER)]
    lines.extend(','.join(str(value) for value in row) for row in rows)
    return ('\n'.join(lines) + '\n').encode('utf-8')


class A27HTTPBase(unittest.TestCase):
    def start(self, *, pilot_only=False, public_origin='', token=TOKEN, handler_wrapper=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, token, public_origin, pilot_only=pilot_only, auth_iterations=1000)
        self.addCleanup(self.service.close)
        handler = self.service.handler()
        if handler_wrapper is not None:
            handler = handler_wrapper(handler)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'

    def add_account(self, tenant_name='Operator A', email='a@example.com'):
        tenant = self.service.auth.create_tenant(tenant_name)
        self.service.auth.create_user(tenant, email, PASSWORD, 'member')
        return tenant, email

    def request(self, method, path, *, body=None, raw=None, headers=None, cookie='',
                origin=True, csrf=True, origin_value=None):
        merged = {}
        if origin:
            merged['Origin'] = PUBLIC_ORIGIN if origin_value else self.base
        if csrf:
            merged['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            merged['Cookie'] = cookie
        payload = raw
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            merged['Content-Type'] = 'application/json'
        elif raw is not None:
            merged.setdefault('Content-Type', 'application/json')
        merged.update(headers or {})
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=payload, headers=merged)
            response = connection.getresponse()
            data = response.read()
            response_headers = {key: value for key, value in response.getheaders()}
            status = response.status
        finally:
            connection.close()
        ctype = response_headers.get('Content-Type', '')
        if 'json' in ctype and data:
            parsed = json.loads(data.decode('utf-8'))
        elif ctype.startswith('text/') or 'csv' in ctype:
            parsed = data.decode('utf-8', 'replace')
        else:
            parsed = data
        return status, parsed, response_headers

    def login(self, email, password=PASSWORD, headers=None):
        status, payload, response_headers = self.request(
            'POST', '/api/pilot/login', body={'email': email, 'password': password},
            cookie='', headers=headers or {})
        self.assertEqual(status, 200, payload)
        self.assertIn('atlasiq_pilot_session=', response_headers['Set-Cookie'])
        return response_headers['Set-Cookie'].split(';', 1)[0]


class A27GateAndProtocolTests(A27HTTPBase):
    def test_p2_1_blocked_variants_and_unsupported_methods_404_before_origin_csrf(self):
        self.start(pilot_only=True)
        blocked = [
            ('GET', '/api/login/', {}),
            ('GET', '/%6f%66%66%69%63%65/', {}),
            ('GET', '/api/%76%31/sites', {}),
            ('GET', '/api/mining%2Fdemo', {}),
            ('GET', '/api/v1/sites/', {}),
            ('GET', '/pilot/extra', {}),
            ('GET', '/pilot/extra/', {}),
            ('GET', '/assets/%73issingue-replay.js', {}),
            ('POST', '/api/login/', {'body': {}}),
            ('POST', '/office/', {'body': {}}),
            ('DELETE', '/office/', {}),
            ('DELETE', '/api/v1/sites/', {}),
            ('PUT', '/office/', {}),
            ('PATCH', '/api/v1/sites', {}),
            ('OPTIONS', '/api/login/', {}),
        ]
        for method, path, options in blocked:
            with self.subTest(method=method, path=path):
                status, payload, headers = self.request(
                    method, path, origin=False, csrf=False, **options)
                self.assertEqual(status, 404, (method, path, payload))
                self.assertEqual(payload['error'], 'Not found')
                self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        # Allowed pilot shell aliases, non-replay assets and health remain 200.
        for path in ('/mining', '/mining/', '/pilot', '/pilot/', '/assets/mining.js', '/api/health'):
            status, payload, headers = self.request('GET', path)
            self.assertEqual(status, 200, path)
        # Unsupported method on a known allowed path returns safe JSON 405
        # + Allow: GET (A608), still before Origin/CSRF handling.
        status, payload, headers = self.request('PUT', '/api/health', origin=False, csrf=False)
        self.assertEqual(status, 405)
        self.assertEqual(headers.get('Allow'), 'GET')
        self.assertEqual(payload['error'], 'Method not allowed')
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertEqual(headers.get('Server'), 'AtlasIQ')

    def test_p2_1_cloud_wrapper_gate_precedes_origin_on_delete_and_post(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp, '', PUBLIC_ORIGIN, True, auth_iterations=1000)
            config = CloudConfig(PUBLIC_ORIGIN, 'offline-token-' + 'x' * 32, tmp, 10000,
                                 pilot_only=True)
            handler = _cloud_handler(service, config)
            server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def request(method, path, headers=None, body=None):
                    merged = {'Host': PUBLIC_HOST}
                    raw = None
                    if body is not None:
                        raw = json.dumps(body).encode('utf-8')
                        merged['Content-Type'] = 'application/json'
                    merged.update(headers or {})
                    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    try:
                        connection.request(method, path, body=raw, headers=merged)
                        response = connection.getresponse()
                        data = response.read()
                        return response.status, json.loads(data) if data else None
                    finally:
                        connection.close()

                # Blocked paths return 404 even without Origin/CSRF (valid public Host).
                for method, path, body in (
                        ('DELETE', '/office/', None), ('DELETE', '/api/v1/sites/', None),
                        ('DELETE', '/%6f%66%66%69%63%65/', None),
                        ('POST', '/office/', {}), ('POST', '/api/login/', {'token': 'x'}),
                        ('PUT', '/office/', None), ('PATCH', '/api/v1/sites', None)):
                    status, payload = request(method, path, body=body)
                    self.assertEqual(status, 404, (method, path, payload))
                    self.assertEqual(payload['error'], 'Not found')
                # Unblocked pilot DELETE without Origin still hits the CSRF/origin gate.
                status, payload = request('DELETE', '/api/pilot/sites/site-a/readings')
                self.assertEqual(status, 403)
                self.assertEqual(payload['error'],
                                 'Same-origin authorization required. Reload the page.')
                # GET encoded blocked path is 404 under the cloud Host policy.
                status, payload = request('GET', '/%6f%66%66%69%63%65/')
                self.assertEqual(status, 404)
                self.assertEqual(payload['error'], 'Not found')
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                service.close()

    def raw_exchange(self, request_bytes):
        sock = socket.create_connection(('127.0.0.1', self.port), timeout=5)
        try:
            sock.sendall(request_bytes)
            sock.settimeout(2)
            chunks = []
            while True:
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    break
                if not chunk:
                    break
                chunks.append(chunk)
            data = b''.join(chunks)
        finally:
            sock.close()
        head, body = data.split(b'\r\n\r\n', 1)
        lines = head.split(b'\r\n')
        status = int(lines[0].split(b' ')[1])
        headers = {}
        for line in lines[1:]:
            key, value = line.split(b':', 1)
            headers[key.decode().strip()] = value.decode().strip()
        return status, json.loads(body.decode('utf-8')), headers, data

    def test_p2_2_malformed_raw_requests_have_json_headers_request_id_and_safe_log(self):
        self.start()
        cases = [
            (b'BADREQUEST\r\n\r\n', 400, 'Bad request', 'BadRequest', b'BADREQUEST'),
            (f'GET /api/health HTTP/9.9\r\nHost: 127.0.0.1:{self.port}\r\n\r\n'.encode(),
             505, 'HTTP version not supported', 'HTTPError', b'HTTP/9.9'),
        ]
        for raw, expected_status, expected_error, expected_class, raw_marker in cases:
            with self.subTest(raw=raw[:25]):
                output = io.StringIO()
                with redirect_stderr(output):
                    status, payload, headers, response = self.raw_exchange(raw)
                self.assertEqual(status, expected_status)
                self.assertEqual(payload['error'], expected_error)
                self.assertRegex(payload['request_id'], r'^[0-9a-f]{32}$')
                self.assertEqual(payload['request_id'], headers['X-Request-ID'])
                self.assertIn("default-src 'self'", headers['Content-Security-Policy'])
                self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
                self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
                self.assertNotIn(b'<title>Error response</title>', response)
                self.assertNotIn(raw_marker, response)
                log_text = output.getvalue()
                self.assertNotIn(raw_marker.decode(), log_text)
                lines = [line for line in log_text.splitlines() if line.strip()]
                self.assertEqual(len(lines), 1, log_text)
                record = json.loads(lines[0])
                self.assertEqual(set(record), {'request_id', 'route', 'status', 'error_class'})
                self.assertEqual(record['request_id'], headers['X-Request-ID'])
                self.assertEqual(record['status'], expected_status)
                self.assertEqual(record['error_class'], expected_class)


class A27QuotaAndAuditTests(A27HTTPBase):
    def test_p2_5_write_row_and_export_limits_are_per_tenant(self):
        self.start()
        _, email_a = self.add_account('Operator A', 'a@example.com')
        _, email_b = self.add_account('Operator B', 'b@example.com')
        cookie_a, cookie_b = self.login(email_a), self.login(email_b)
        self.service.pilot_write_limit = 2
        for _ in range(2):
            status, payload, _ = self.request(
                'POST', '/api/pilot/readings', body=reading(), cookie=cookie_a)
            self.assertEqual(status, 201, payload)
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings', body=reading(), cookie=cookie_a)
        self.assertEqual(status, 429)
        self.assertIn('Too many pilot write requests', payload['error'])
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings/import',
            raw=csv_text([['csv-site', '2020-01-01T00:00:00+00:00', 500000, 185000, 4200, 50000, '', '', '']]),
            headers={'Content-Type': 'text/csv'}, cookie=cookie_a)
        self.assertEqual(status, 429)
        self.assertIn('Too many pilot write requests', payload['error'])
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings', body=reading(), cookie=cookie_b)
        self.assertEqual(status, 201, payload)  # tenant B bucket is separate

        # Row limit (tenant-scoped) counts valid rows and rejects atomically.
        self.service.limits.clear()
        self.service.pilot_write_limit = 120
        self.service.pilot_rows_limit = 2
        for _ in range(2):
            status, payload, _ = self.request(
                'POST', '/api/pilot/readings', body=reading(), cookie=cookie_b)
            self.assertEqual(status, 201, payload)
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings', body=reading(), cookie=cookie_b)
        self.assertEqual(status, 429)
        self.assertIn('Pilot row limit reached', payload['error'])
        # Fresh tenant C has its own row bucket and can still write.
        _, email_c = self.add_account('Operator C', 'c@example.com')
        cookie_c = self.login(email_c)
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings', body=reading(), cookie=cookie_c)
        self.assertEqual(status, 201, payload)

        # Export limit (tenant-scoped).
        self.service.limits.clear()
        self.service.pilot_rows_limit = 2000
        self.service.pilot_export_limit = 1
        status, _, _ = self.request('GET', '/api/pilot/export.csv', cookie=cookie_c)
        self.assertEqual(status, 200)
        status, payload, _ = self.request('GET', '/api/pilot/export.csv', cookie=cookie_c)
        self.assertEqual(status, 429)
        self.assertIn('Too many export requests', payload['error'])
        status, _, _ = self.request('GET', '/api/pilot/export.csv', cookie=cookie_a)
        self.assertEqual(status, 200)  # A's export bucket is independent

    def test_p2_5_storage_caps_reject_atomically_and_surface_429(self):
        self.start()
        _, email_a = self.add_account('Operator A', 'a@example.com')
        cookie_a = self.login(email_a)
        status, _, _ = self.request('POST', '/api/pilot/readings', body=reading(), cookie=cookie_a)
        self.assertEqual(status, 201)
        tenant_a = self.service.auth.resolve_session(cookie_a.split('=', 1)[1])['tenant_id']
        audit_before = self.service.pilot_store.list_audit(tenant_a)
        self.service.pilot_store.max_readings_per_tenant = 1
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings', body=reading(site_id='site-b'), cookie=cookie_a)
        self.assertEqual(status, 429)
        self.assertEqual(payload['error'], 'Pilot storage quota reached; no rows written')
        self.assertEqual(len(self.service.pilot_store.list_readings(tenant_a)), 1)
        self.assertEqual(self.service.pilot_store.list_audit(tenant_a), audit_before)

        # Byte cap rejects before writing anything for that tenant.
        _, email_b = self.add_account('Operator B', 'b@example.com')
        cookie_b = self.login(email_b)
        tenant_b = self.service.auth.resolve_session(cookie_b.split('=', 1)[1])['tenant_id']
        self.service.pilot_store.max_readings_per_tenant = 5000
        self.service.pilot_store.max_bytes_per_tenant = 10
        status, payload, _ = self.request('POST', '/api/pilot/readings', body=reading(), cookie=cookie_b)
        self.assertEqual(status, 429)
        self.assertEqual(payload['error'], 'Pilot storage quota reached; no rows written')
        self.assertEqual(self.service.pilot_store.list_readings(tenant_b), [])
        self.assertEqual(self.service.pilot_store.list_audit(tenant_b), [])

        # Audit cap fails export/delete closed (nothing exported/deleted).
        self.service.pilot_store.max_bytes_per_tenant = 8 * 1024 * 1024
        _, email_c = self.add_account('Operator C', 'c@example.com')
        cookie_c = self.login(email_c)
        tenant_c = self.service.auth.resolve_session(cookie_c.split('=', 1)[1])['tenant_id']
        self.service.pilot_store.max_audit_per_tenant = 1
        status, created, _ = self.request('POST', '/api/pilot/readings', body=reading(), cookie=cookie_c)
        self.assertEqual(status, 201, created)
        status, payload, _ = self.request('GET', '/api/pilot/export.csv', cookie=cookie_c)
        self.assertEqual(status, 429)
        self.assertEqual(payload['error'], 'Audit storage quota reached; export not recorded')
        self.assertEqual(len(self.service.pilot_store.list_audit(tenant_c)), 1)
        status, payload, _ = self.request(
            'DELETE', '/api/pilot/sites/site-a/readings', body={'confirm': 'site-a'}, cookie=cookie_c)
        self.assertEqual(status, 429)
        self.assertEqual(payload['error'], 'Audit storage quota reached; nothing deleted')
        self.assertEqual(len(self.service.pilot_store.list_readings(tenant_c)), 1)
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_p2_5_concurrent_cap_is_atomic_across_connections(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pilot.sqlite3'
            first = PilotStore(path, max_readings_per_tenant=5)
            second = PilotStore(path, max_readings_per_tenant=5)
            try:
                def write(index):
                    store = first if index % 2 == 0 else second
                    try:
                        store.insert_readings('ten_cap', [reading(site_id=f'site-{index}',
                                                                  measured_at='2020-01-01T00:00:00+00:00')],
                                              actor='a@example.com', source='manual')
                        return True
                    except PilotQuotaExceeded:
                        return False
                with ThreadPoolExecutor(max_workers=8) as pool:
                    outcomes = list(pool.map(write, range(12)))
                self.assertEqual(sum(outcomes), 5)
                self.assertEqual(len(first.list_readings('ten_cap', limit=500)), 5)
                self.assertTrue(first.verify_audit_chain()['ok'])
                self.assertTrue(second.verify_audit_chain()['ok'])
            finally:
                first.close()
                second.close()

    def test_p2_5_missing_lookup_not_audited_as_foreign_and_lookup_limit(self):
        self.start()
        _, email_a = self.add_account('Operator A', 'a@example.com')
        _, email_b = self.add_account('Operator B', 'b@example.com')
        cookie_a, cookie_b = self.login(email_a), self.login(email_b)
        status, created, _ = self.request(
            'POST', '/api/pilot/readings', body=reading(site_id='site-b'), cookie=cookie_b)
        self.assertEqual(status, 201)
        foreign_id = created['reading']['id']

        def denials(cookie):
            audit = self.request('GET', '/api/pilot/audit', cookie=cookie)[1]
            return [entry for entry in audit['auth_entries'] if entry['event'] == 'tenant_access_denied']

        before = len(denials(cookie_a))
        status, missing_payload, _ = self.request(
            'GET', '/api/pilot/readings/rd_' + '0' * 24, cookie=cookie_a)
        self.assertEqual(status, 404)
        self.assertEqual(len(denials(cookie_a)), before)  # benign missing: no denial audit
        status, foreign_payload, _ = self.request(
            'GET', '/api/pilot/readings/' + foreign_id, cookie=cookie_a)
        self.assertEqual(status, 404)
        self.assertEqual(foreign_payload['error'], missing_payload['error'])
        denials_after = denials(cookie_a)
        self.assertEqual(len(denials_after), before + 1)
        self.assertEqual(denials_after[0]['detail'], 'tenant_scope_mismatch')

        self.service.pilot_lookup_limit = 1
        self.service.limits.clear()
        self.assertEqual(self.request('GET', '/api/pilot/readings/rd_' + '1' * 24,
                                      cookie=cookie_a)[0], 404)
        status, payload, _ = self.request('GET', '/api/pilot/readings/rd_' + '2' * 24,
                                          cookie=cookie_a)
        self.assertEqual(status, 429)
        self.assertIn('Too many reading lookups', payload['error'])

    def test_p2_8_rejected_writes_are_audited_with_bounded_redacted_detail(self):
        self.start()
        _, email_a = self.add_account('Operator A', 'a@example.com')
        cookie = self.login(email_a)
        tenant = self.service.auth.resolve_session(cookie.split('=', 1)[1])['tenant_id']

        # Manual validation rejection.
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings',
            body=reading(site_id=SECRET, level=-5), cookie=cookie)
        self.assertEqual(status, 422)
        items = self.service.pilot_store.list_audit(tenant)
        self.assertEqual(items[0]['action'], 'reading_rejected')
        self.assertEqual(items[0]['entity_id'], None)
        self.assertLessEqual(set(items[0]['detail']), {'reason', 'count'})
        self.assertEqual(items[0]['detail']['reason'], 'validation_failed')
        self.assertNotIn(SECRET, json.dumps(items[0]))

        # CSV row-error rejection.
        raw = csv_text([[SECRET, '2020-01-01T00:00:00+00:00', 500000, 999999, 4200, 50000, '', '', '']])
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings/import', raw=raw,
            headers={'Content-Type': 'text/csv'}, cookie=cookie)
        self.assertEqual(status, 422)
        items = self.service.pilot_store.list_audit(tenant)
        self.assertEqual(items[0]['action'], 'csv_import_rejected')
        self.assertLessEqual(set(items[0]['detail']), {'reason', 'count'})
        self.assertNotIn(SECRET, json.dumps(items[0]))

        # Delete confirmation rejection (authenticated) with no site id in audit.
        status, _, _ = self.request(
            'POST', '/api/pilot/readings', body=reading(site_id='safe-site'), cookie=cookie)
        self.assertEqual(status, 201)
        status, payload, _ = self.request(
            'DELETE', '/api/pilot/sites/safe-site/readings',
            body={'confirm': SECRET}, cookie=cookie)
        self.assertEqual(status, 422)
        items = self.service.pilot_store.list_audit(tenant)
        self.assertEqual(items[0]['action'], 'data_deletion_rejected')
        self.assertEqual(items[0]['entity_id'], None)
        self.assertEqual(items[0]['detail'], {'reason': 'confirmation_mismatch'})
        self.assertNotIn(SECRET, json.dumps(items[0]))
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])


class A27LoginAndCookieTests(A27HTTPBase):
    def test_p2_6_local_peer_limit_ignores_forwarded_for_and_https_raises_peer_bucket(self):
        self.start()
        for index in range(20):
            status, payload, _ = self.request(
                'POST', '/api/pilot/login',
                body={'email': f'unknown{index}@example.com', 'password': 'wrong-password-1'},
                headers={'X-Forwarded-For': f'203.0.113.{index}'}, cookie='')
            self.assertEqual(status, 401)
        status, payload, _ = self.request(
            'POST', '/api/pilot/login',
            body={'email': 'another@example.com', 'password': 'wrong-password-1'},
            headers={'X-Forwarded-For': '198.51.100.77'}, cookie='')
        self.assertEqual(status, 429)
        self.assertIn('Too many sign-in attempts', payload['error'])

        # HTTPS public deployment: the shared TLS-proxy peer bucket is raised, so
        # >20 different accounts from one socket peer are not blanket-429ed.
        self.start(public_origin=PUBLIC_ORIGIN)
        https_headers = {'Host': PUBLIC_HOST, 'Origin': PUBLIC_ORIGIN}
        for index in range(25):
            status, payload, _ = self.request(
                'POST', '/api/pilot/login',
                body={'email': f'proxy-user{index}@example.com', 'password': 'wrong-password-1'},
                headers=https_headers, cookie='')
            self.assertEqual(status, 401, (index, payload))
        # Per-account bucket still applies (20/min) independent of the peer bucket.
        for index in range(20):
            status, payload, _ = self.request(
                'POST', '/api/pilot/login',
                body={'email': 'target@example.com', 'password': 'wrong-password-1'},
                headers=https_headers, cookie='')
            self.assertEqual(status, 401, (index, payload))
        status, payload, _ = self.request(
            'POST', '/api/pilot/login',
            body={'email': 'target@example.com', 'password': 'wrong-password-1'},
            headers=https_headers, cookie='')
        self.assertEqual(status, 429)
        self.assertIn('Too many sign-in attempts', payload['error'])

    def test_p2_6_pbkdf2_runs_outside_auth_lock_and_write_transaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'auth.sqlite3')
            store = TenantAuthStore(path, iterations=1000)
            self.addCleanup(store.close)
            tenant = store.create_tenant('Operator A')
            store.create_user(tenant, 'a@example.com', PASSWORD, 'member')
            token, _ = store.authenticate('a@example.com', PASSWORD)
            entered, release = threading.Event(), threading.Event()

            def slow_verify(_password, _stored):
                entered.set()
                release.wait(3)
                return False

            result = {}

            def attempt():
                try:
                    store.authenticate('a@example.com', 'wrong-password-1')
                except AuthError as exc:
                    result['error'] = str(exc)

            with patch('corridor_lifeline.tenant_auth._verify_password', side_effect=slow_verify):
                worker = threading.Thread(target=attempt)
                worker.start()
                self.assertTrue(entered.wait(2))
                started = time.monotonic()
                # Same connection reads/writes and a second SQLite connection
                # must not block on PBKDF2: no store lock or BEGIN IMMEDIATE held.
                self.assertEqual(store.resolve_session(token)['tenant_id'], tenant)
                store.create_tenant('Concurrent same connection')
                other = TenantAuthStore(path, iterations=1000)
                try:
                    other.create_tenant('Concurrent other connection')
                finally:
                    other.close()
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 1.5)
                release.set()
                worker.join(timeout=3)
                self.assertFalse(worker.is_alive())
            self.assertEqual(result.get('error'), 'Invalid email or password')
            self.assertTrue(store.verify_audit_chain()['ok'])
            events = [row['event'] for row in store.audit_for_tenant(tenant)]
            self.assertIn('login_failed', events)

    def test_p2_9_duplicate_and_malformed_cookies_rejected(self):
        self.start()
        _, email_a = self.add_account('Operator A', 'a@example.com')
        cookie = self.login(email_a)
        token = cookie.split('=', 1)[1]
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie)[0], 200)
        # Unrelated distinct cookie is tolerated.
        self.assertEqual(self.request('GET', '/api/pilot/session',
                                      cookie=f'{cookie}; theme=dark')[0], 200)
        rejected = [
            f'{cookie}; {cookie}',
            f'{cookie}; atlasiq_pilot_session=bogus',
            f'atlasiq_pilot_session=bogus; {cookie}',
            'atlasiq_pilot_session',
            f'atlasiq_pilot_session="{token}"',
            f'=x; {cookie}',
            f'theme=dark; theme=light; {cookie}',
        ]
        for bad_cookie in rejected:
            with self.subTest(cookie=bad_cookie[:60]):
                status, payload, _ = self.request('GET', '/api/pilot/session', cookie=bad_cookie)
                self.assertEqual(status, 401, bad_cookie)
                self.assertIn('error', payload)

        # Shared session duplicate/malformed cookies also fail closed.
        status, _, response_headers = self.request(
            'POST', '/api/login', body={'token': TOKEN}, cookie='')
        self.assertEqual(status, 200)
        shared = response_headers['Set-Cookie'].split(';', 1)[0]
        self.assertEqual(self.request('GET', '/api/mining/demo', cookie=shared)[0], 200)
        self.assertEqual(self.request('GET', '/api/mining/demo',
                                      cookie=f'{shared}; theme=dark')[0], 200)
        for bad_cookie in (f'{shared}; {shared}', 'atlasiq_session', 'atlasiq_session="x"'):
            with self.subTest(shared_cookie=bad_cookie[:60]):
                self.assertEqual(self.request('GET', '/api/mining/demo', cookie=bad_cookie)[0], 401)
        # Duplicate pilot cookie still fails closed on legacy routes too.
        self.assertEqual(self.request('GET', '/api/mining/demo',
                                      cookie=f'{cookie}; {cookie}')[0], 401)
        self.assertIsNone(parse_unique_cookies(f'{cookie}; {cookie}'))
        self.assertEqual(parse_unique_cookies('theme=dark; lang=en'), {'theme': 'dark', 'lang': 'en'})


class A27FilesystemTests(unittest.TestCase):
    def test_p2_7_private_permissions_under_umasks_and_journal_mode(self):
        for umask in (0o022, 0o000):
            with self.subTest(umask=oct(umask)):
                with tempfile.TemporaryDirectory() as directory:
                    os.chmod(directory, 0o755)
                    old = os.umask(umask)
                    try:
                        service = MiningService(directory, TOKEN, auth_iterations=1000)
                        try:
                            self.assertEqual(stat.S_IMODE(os.stat(directory).st_mode), 0o700)
                            for name in ('auth.sqlite3', 'pilot.sqlite3'):
                                self.assertEqual(
                                    stat.S_IMODE(os.stat(Path(directory) / name).st_mode), 0o600, name)
                            tenant = service.auth.create_tenant('Operator A')
                            service.auth.create_user(tenant, 'a@example.com', PASSWORD, 'member')
                            service.pilot_store.insert_readings(
                                tenant, [reading(measured_at='2020-01-01T00:00:00+00:00')],
                                actor='a@example.com', source='manual')
                            # Active SQLite journal inherits private 0600 mode.
                            raw = sqlite3.connect(str(Path(directory) / 'pilot.sqlite3'))
                            try:
                                raw.execute('BEGIN IMMEDIATE')
                                # A581 append-only trigger blocks raw UPDATE;
                                # drop it inside this rolled-back transaction
                                # only to force an active journal write.
                                raw.execute('DROP TRIGGER trg_pilot_audit_no_update')
                                raw.execute("UPDATE pilot_audit SET actor='changed'")
                                journal = Path(directory) / 'pilot.sqlite3-journal'
                                self.assertTrue(journal.exists())
                                self.assertEqual(stat.S_IMODE(os.stat(journal).st_mode), 0o600)
                                self.assertFalse(journal.is_symlink())
                                raw.rollback()
                            finally:
                                raw.close()
                        finally:
                            service.close()
                    finally:
                        os.umask(old)

    def test_p2_7_pilot_admin_forces_private_dir_and_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            admin_dir = base / 'admin-data'
            admin_dir.mkdir()
            os.chmod(admin_dir, 0o755)
            store = pilot_admin._auth(str(admin_dir))
            store.close()
            self.assertEqual(stat.S_IMODE(os.stat(admin_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(admin_dir / 'auth.sqlite3').st_mode), 0o600)

            real_dir = base / 'real-data'
            prepare_private_directory(real_dir)
            link_dir = base / 'link-data'
            link_dir.symlink_to(real_dir, target_is_directory=True)
            with self.assertRaises(ValueError):
                pilot_admin._auth(str(link_dir))
            with self.assertRaises(ValueError):
                MiningService(str(link_dir), TOKEN, auth_iterations=1000)

            target = base / 'target.bin'
            target.write_bytes(b'untouched')
            auth_link = base / 'auth.sqlite3'
            auth_link.symlink_to(target)
            with self.assertRaises(ValueError):
                TenantAuthStore(str(auth_link))
            pilot_link = base / 'pilot.sqlite3'
            pilot_link.symlink_to(target)
            with self.assertRaises(ValueError):
                PilotStore(pilot_link)

            sidecar_dir = base / 'sidecar-data'
            prepare_private_directory(sidecar_dir)
            (sidecar_dir / 'auth.sqlite3-journal').symlink_to(target)
            with self.assertRaises(ValueError):
                TenantAuthStore(str(sidecar_dir / 'auth.sqlite3'))
            self.assertEqual(target.read_bytes(), b'untouched')


class A27AuditChainTests(unittest.TestCase):
    def test_p2_8_hash_chains_verify_and_detect_tampering_without_self_healing(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Pilot audit chain.
            path = Path(tmp) / 'pilot.sqlite3'
            store = PilotStore(path)
            tenant = 'ten_chain'
            store.insert_readings(tenant, [reading(measured_at='2020-01-01T00:00:00+00:00')],
                                  actor='a@example.com', source='manual')
            store.add_audit(tenant, 'a@example.com', 'data_export', detail={'format': 'csv'})
            result = store.verify_audit_chain()
            self.assertTrue(result['ok'])
            self.assertEqual(result['checked'], 2)
            with store._lock:
                # Simulate a stronger raw writer: bypass the A581 append-only
                # trigger first, then tamper; the hash chain must detect it.
                store._db.execute('DROP TRIGGER IF EXISTS trg_pilot_audit_no_update')
                store._db.execute("UPDATE pilot_audit SET action='tampered' WHERE id=1")
                store._db.commit()
            broken = store.verify_audit_chain()
            self.assertFalse(broken['ok'])
            self.assertEqual(broken['broken_at'], 1)
            self.assertEqual(broken['reason'], 'entry_hash_mismatch')
            store.close()
            reopened = PilotStore(path)
            try:
                # Reopening must not silently repair a populated invalid chain.
                self.assertFalse(reopened.verify_audit_chain()['ok'])
            finally:
                reopened.close()

            # Auth audit chain + tamper detection.
            auth_path = Path(tmp) / 'auth.sqlite3'
            auth = TenantAuthStore(str(auth_path), iterations=1000)
            tenant_a = auth.create_tenant('Operator A')
            auth.create_user(tenant_a, 'a@example.com', PASSWORD)
            auth.authenticate('a@example.com', PASSWORD)
            self.assertTrue(auth.verify_audit_chain()['ok'])
            with auth._lock:
                auth._db.execute('DROP TRIGGER IF EXISTS trg_auth_audit_no_update')
                auth._db.execute("UPDATE auth_audit SET event='tampered' WHERE id=1")
                auth._db.commit()
            broken_auth = auth.verify_audit_chain()
            self.assertFalse(broken_auth['ok'])
            self.assertEqual(broken_auth['broken_at'], 1)
            auth.close()
            reopened_auth = TenantAuthStore(str(auth_path), iterations=1000)
            try:
                self.assertFalse(reopened_auth.verify_audit_chain()['ok'])
            finally:
                reopened_auth.close()

    def test_p2_8_legacy_audit_tables_backfill_chain_on_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy_pilot = Path(tmp) / 'legacy-pilot.sqlite3'
            db = sqlite3.connect(str(legacy_pilot))
            db.executescript(
                "CREATE TABLE pilot_audit (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " at TEXT NOT NULL, tenant_id TEXT NOT NULL, actor TEXT NOT NULL,"
                " action TEXT NOT NULL, entity_id TEXT, detail TEXT NOT NULL);"
                " INSERT INTO pilot_audit(at,tenant_id,actor,action,entity_id,detail)"
                " VALUES('2020-01-01T00:00:00+00:00','ten_old','a@example.com','reading_manual','r1','{}');")
            db.commit()
            db.close()
            store = PilotStore(legacy_pilot)
            try:
                self.assertTrue(store.verify_audit_chain()['ok'])
                self.assertEqual(store.verify_audit_chain()['checked'], 1)
            finally:
                store.close()

            legacy_auth = Path(tmp) / 'legacy-auth.sqlite3'
            db = sqlite3.connect(str(legacy_auth))
            db.executescript(
                "CREATE TABLE auth_audit (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " at REAL NOT NULL, event TEXT NOT NULL, user_id TEXT, tenant_id TEXT, detail TEXT);"
                " INSERT INTO auth_audit(at,event,user_id,tenant_id,detail)"
                " VALUES(1000.0,'tenant_created',NULL,'ten_old','');")
            db.commit()
            db.close()
            auth = TenantAuthStore(str(legacy_auth), iterations=1000)
            try:
                self.assertTrue(auth.verify_audit_chain()['ok'])
                self.assertEqual(auth.verify_audit_chain()['checked'], 1)
            finally:
                auth.close()


if __name__ == '__main__':
    unittest.main()
