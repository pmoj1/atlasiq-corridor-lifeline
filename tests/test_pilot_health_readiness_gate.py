"""A485 health/readiness and graceful-degradation gate proof.

Deterministic synthetic/local tests only: disposable private SQLite in a temp
directory, real in-process MiningService + loopback HTTP server, fixed synthetic
fixtures. No real customer data, secrets, email/SMTP, network beyond loopback,
deployment, DNS, provider calls, spending, signups or package installs.

Audited behavior exercised here (no production edit unless a real gap is proven):
- ``GET /api/health`` is a fixed liveness probe and stays 200/ok while storage is
  unavailable or the service is draining.
- ``GET /api/ready`` is a read-only dependency readiness probe: 200 ready with
  ``checks`` when stores are intact; fixed 503 ``not_ready`` shape with
  ``request_id`` when the pilot/auth stores fail or the service is closing.
- Storage-unavailable pilot GET/POST surfaces return fixed, secret-free 503
  JSON shapes (``error`` + ``request_id``); readiness keeps its documented
  ``Ready`` exception (``service/status/mode/checks/request_id``, no ``error``).
- After restoring the original SQLite bytes, health/readiness and pilot routes
  recover without a restart; failed requests do not mutate the corrupt bytes.
- Error bodies, headers and structured stderr logs never leak synthetic fixture
  values, data paths, database filenames or exception text.
"""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

TOKEN = 'synthetic-a485-access-token-DO-NOT-LEAK-7c1f'
EMAIL = 'synthetic.a485.operator@example.invalid'
PASSWORD = 'synthetic-a485-password-DO-NOT-LEAK-9a2e'
TENANT_NAME = 'Synthetic A485 Readiness Tenant DO-NOT-LEAK'
SITE_ID = 'synthetic-a485-site-DO-NOT-LEAK'
RECOVERED_SITE_ID = 'synthetic-a485-recovered-site-DO-NOT-LEAK'
SYNTHETIC_LEVEL = 185432
SECOND_LEVEL = 179876
SYNTHETIC_BURN = 4211
PILOT_CORRUPT_MARKER = 'SYNTHETIC-A485-PILOT-CORRUPT-PAYLOAD-DO-NOT-LEAK'
AUTH_CORRUPT_MARKER = 'SYNTHETIC-A485-AUTH-CORRUPT-PAYLOAD-DO-NOT-LEAK'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
READING = {
    'site_id': SITE_ID,
    'measured_at': '2026-12-22T00:00:00+00:00',
    'tank_capacity_l': 500000,
    'fuel_level_l': SYNTHETIC_LEVEL,
    'burn_lph': SYNTHETIC_BURN,
    'reserve_l': 50000,
    'next_delivery_at': '2026-12-23T12:00:00+00:00',
    'next_delivery_l': 120000,
    'delivery_confirmed': True,
}
SECOND_READING = {
    'site_id': RECOVERED_SITE_ID,
    'measured_at': '2026-12-22T01:00:00+00:00',
    'tank_capacity_l': 500000,
    'fuel_level_l': SECOND_LEVEL,
    'burn_lph': SYNTHETIC_BURN,
    'reserve_l': 50000,
}
READY_OK_KEYS = {'service', 'status', 'mode', 'checks'}


class PilotHealthReadinessGateTests(unittest.TestCase):
    def start_service(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data_dir = Path(tmp.name)
        service = MiningService(str(data_dir), TOKEN, pilot_only=True,
                                auth_iterations=1000)
        self.addCleanup(service.close)
        tenant = service.auth.create_tenant(TENANT_NAME)
        service.auth.create_user(tenant, EMAIL, PASSWORD, 'member')
        service.pilot_store.insert_readings(
            tenant, [READING], actor=EMAIL, source='manual')
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        return data_dir, service, f'http://127.0.0.1:{server.server_port}'

    def http(self, base, path, *, method='GET', body=None, headers=None):
        headers = dict(headers or {})
        raw_body = None
        if body is not None:
            raw_body = json.dumps(body).encode('utf-8')
            headers.setdefault('Content-Type', 'application/json')
        request = Request(base + path, data=raw_body, method=method,
                          headers=headers)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        try:
            raw = response.read()
            headers_obj = response.headers
            status = response.status
        finally:
            response.close()
        try:
            payload = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            payload = None
        return status, payload, headers_obj, raw

    def csrf(self, base):
        status, payload, headers, raw = self.http(base, '/api/pilot/csrf')
        self.assertEqual(status, 200)
        self.assertIn('csrf_token', payload)
        return payload['csrf_token']

    def login(self, base, csrf):
        status, payload, headers, raw = self.http(
            base, '/api/pilot/login', method='POST',
            body={'email': EMAIL, 'password': PASSWORD},
            headers={'Origin': base, 'X-AtlasIQ-Token': csrf})
        self.assertEqual(status, 200, (payload, raw[:200]))
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_request_id_matches(self, payload, headers):
        request_id = payload['request_id']
        self.assertRegex(request_id, REQUEST_ID_RE)
        self.assertEqual(request_id, headers['X-Request-ID'])

    def assert_common_json_error(self, status, payload, headers, raw,
                                 expected_error, *, log_text=''):
        self.assertEqual(status, 503)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], expected_error)
        self.assert_request_id_matches(payload, headers)
        self.assertEqual(headers['Content-Type'], 'application/json')
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        self.assertIsNone(headers.get('Set-Cookie'))
        for forbidden in (
                TOKEN, EMAIL, PASSWORD, TENANT_NAME, SITE_ID,
                RECOVERED_SITE_ID, str(SYNTHETIC_LEVEL), str(SECOND_LEVEL),
                str(SYNTHETIC_BURN), PILOT_CORRUPT_MARKER,
                AUTH_CORRUPT_MARKER, 'pilot.sqlite3', 'auth.sqlite3',
                'mining.sqlite3', 'Traceback', 'File "', 'corridor_lifeline/',
                'sqlite', 'DatabaseError', 'OperationalError'):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, raw.decode('utf-8', 'replace'))
                self.assertNotIn(forbidden, json.dumps(dict(headers)))
                self.assertNotIn(forbidden, log_text)

    def test_health_is_liveness_only_while_readiness_tracks_dependencies(self):
        data_dir, service, base = self.start_service()
        status, health, headers, raw = self.http(base, '/api/health')
        self.assertEqual(status, 200)
        self.assertEqual(health, {'service': 'AtlasIQ mining demo',
                                  'status': 'ok', 'mode': 'synthetic'})
        self.assertRegex(headers['X-Request-ID'], REQUEST_ID_RE)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertNotIn('checks', health)
        self.assertNotIn('request_id', health)

        status, ready, headers, raw = self.http(base, '/api/ready')
        self.assertEqual(status, 200)
        self.assertEqual(set(ready), READY_OK_KEYS)
        self.assertEqual(ready, {
            'service': 'AtlasIQ', 'status': 'ready', 'mode': 'pilot',
            'checks': {'auth_store': 'ok', 'pilot_store': 'ok',
                       'ledger': 'not_checked'}})
        self.assertRegex(headers['X-Request-ID'], REQUEST_ID_RE)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertNotIn('request_id', ready)
        # The two probes are distinct: liveness has no dependency verdict and
        # readiness does not report the liveness ``status=ok`` contract.
        self.assertNotEqual(health['status'], ready['status'])
        self.assertEqual(health['mode'], 'synthetic')
        self.assertEqual(ready['mode'], 'pilot')

        stderr = io.StringIO()
        with redirect_stderr(stderr):
            service.closing.set()
            status, health_closing, headers_h, raw_h = self.http(
                base, '/api/health')
            status_r, ready_closing, headers_r, raw_r = self.http(
                base, '/api/ready')
        self.assertEqual(status, 200)
        self.assertEqual(health_closing, {
            'service': 'AtlasIQ mining demo', 'status': 'ok',
            'mode': 'synthetic'})
        self.assertEqual(status_r, 503)
        self.assertEqual(set(ready_closing),
                         {'service', 'status', 'mode', 'checks', 'request_id'})
        self.assertEqual(ready_closing['service'], 'AtlasIQ')
        self.assertEqual(ready_closing['status'], 'not_ready')
        self.assertEqual(ready_closing['mode'], 'pilot')
        self.assertEqual(ready_closing['checks'], {
            'auth_store': 'failed', 'pilot_store': 'failed',
            'ledger': 'not_checked'})
        self.assertNotIn('error', ready_closing)
        self.assert_request_id_matches(ready_closing, headers_r)
        lines = [json.loads(line) for line in stderr.getvalue().splitlines()
                 if line.strip()]
        self.assertEqual(len(lines), 1, stderr.getvalue())
        self.assertEqual(lines[0], {
            'request_id': headers_r['X-Request-ID'], 'route': '/api/ready',
            'status': 503, 'error_class': 'StorageUnavailable'})
        combined = '\n'.join((raw.decode('utf-8'), json.dumps(dict(headers_r)),
                              stderr.getvalue()))
        for forbidden in (TOKEN, EMAIL, PASSWORD, SITE_ID, str(SYNTHETIC_LEVEL),
                          PILOT_CORRUPT_MARKER, 'pilot.sqlite3',
                          'auth.sqlite3', str(data_dir), 'Traceback', 'sqlite'):
            self.assertNotIn(forbidden, combined)
        # Clearing the drain flag restores readiness without a restart.
        service.closing.clear()
        status, ready_again, _, _ = self.http(base, '/api/ready')
        self.assertEqual(status, 200)
        self.assertEqual(ready_again['status'], 'ready')
        self.assertEqual(ready_again['checks'], {
            'auth_store': 'ok', 'pilot_store': 'ok', 'ledger': 'not_checked'})

    def test_pilot_storage_failure_fixed_safe_503_shapes_and_recovery(self):
        data_dir, service, base = self.start_service()
        csrf = self.csrf(base)
        cookie = self.login(base, csrf)
        status, sites, _, _ = self.http(base, '/api/pilot/sites',
                                       headers={'Cookie': cookie})
        self.assertEqual(status, 200)
        self.assertEqual(sites['count'], 1)
        self.assertEqual(sites['items'][0]['site_id'], SITE_ID)
        status, ready, _, _ = self.http(base, '/api/ready')
        self.assertEqual(status, 200)
        self.assertEqual(ready['checks']['pilot_store'], 'ok')

        pilot_path = data_dir / 'pilot.sqlite3'
        auth_path = data_dir / 'auth.sqlite3'
        pilot_before = pilot_path.read_bytes()
        auth_before = auth_path.read_bytes()
        corrupt_bytes = PILOT_CORRUPT_MARKER.encode('utf-8')
        pilot_path.write_bytes(corrupt_bytes)

        stderr = io.StringIO()
        with redirect_stderr(stderr):
            status_h, health, _, _ = self.http(base, '/api/health')
            status_r, ready_fail, headers_r, raw_r = self.http(
                base, '/api/ready')
            status_g, get_fail, headers_g, raw_g = self.http(
                base, '/api/pilot/sites', headers={'Cookie': cookie})
            status_p, post_fail, headers_p, raw_p = self.http(
                base, '/api/pilot/readings', method='POST',
                body=SECOND_READING,
                headers={'Cookie': cookie, 'Origin': base,
                         'X-AtlasIQ-Token': csrf})
        log_text = stderr.getvalue()
        self.assertEqual(status_h, 200)
        self.assertEqual(health, {'service': 'AtlasIQ mining demo',
                                  'status': 'ok', 'mode': 'synthetic'})
        self.assertEqual(status_r, 503)
        self.assertEqual(set(ready_fail),
                         {'service', 'status', 'mode', 'checks', 'request_id'})
        self.assertEqual(ready_fail['service'], 'AtlasIQ')
        self.assertEqual(ready_fail['status'], 'not_ready')
        self.assertEqual(ready_fail['mode'], 'pilot')
        self.assertEqual(ready_fail['checks'], {
            'auth_store': 'ok', 'pilot_store': 'failed',
            'ledger': 'not_checked'})
        self.assertNotIn('error', ready_fail)
        self.assert_request_id_matches(ready_fail, headers_r)
        self.assert_common_json_error(
            status_g, get_fail, headers_g, raw_g, 'Storage unavailable',
            log_text=log_text)
        self.assert_common_json_error(
            status_p, post_fail, headers_p, raw_p,
            'Storage unavailable; no successful save confirmed',
            log_text=log_text)
        self.assertNotIn('pilot.sqlite3', raw_r.decode('utf-8', 'replace'))
        self.assertNotIn('sqlite', raw_r.decode('utf-8', 'replace').lower())
        self.assertEqual(pilot_path.read_bytes(), corrupt_bytes)
        self.assertEqual(auth_path.read_bytes(), auth_before)

        records = [json.loads(line) for line in log_text.splitlines()
                   if line.strip()]
        self.assertEqual(len(records), 3, log_text)
        for record in records:
            self.assertEqual(set(record), {'request_id', 'route', 'status',
                                           'error_class'})
            self.assertEqual(record['status'], 503)
            self.assertEqual(record['error_class'], 'StorageUnavailable')
            self.assertRegex(record['request_id'], REQUEST_ID_RE)
        self.assertEqual([(record['route'], record['request_id']) for record in records], [
            ('/api/ready', ready_fail['request_id']),
            ('/api/pilot/sites', get_fail['request_id']),
            ('/api/pilot/readings', post_fail['request_id']),
        ])

        # Recovery after the original bytes are restored: no restart needed.
        pilot_path.write_bytes(pilot_before)
        status, ready_ok, headers_ok, raw_ok = self.http(base, '/api/ready')
        self.assertEqual(status, 200)
        self.assertEqual(ready_ok, {
            'service': 'AtlasIQ', 'status': 'ready', 'mode': 'pilot',
            'checks': {'auth_store': 'ok', 'pilot_store': 'ok',
                       'ledger': 'not_checked'}})
        stderr_after = io.StringIO()
        with redirect_stderr(stderr_after):
            status, sites_ok, _, _ = self.http(
                base, '/api/pilot/sites', headers={'Cookie': cookie})
            status_new, created, _, raw_created = self.http(
                base, '/api/pilot/readings', method='POST',
                body=SECOND_READING,
                headers={'Cookie': cookie, 'Origin': base,
                         'X-AtlasIQ-Token': csrf})
            status_final, ready_final, _, _ = self.http(base, '/api/ready')
        self.assertEqual(status, 200)
        self.assertEqual(sites_ok['count'], 1)
        self.assertEqual(status_new, 201, raw_created[:200])
        self.assertIn('reading', created)
        self.assertIn('audit', created)
        self.assertEqual(status_final, 200)
        self.assertEqual(ready_final['status'], 'ready')
        self.assertEqual(ready_final['checks']['pilot_store'], 'ok')
        self.assertEqual(stderr_after.getvalue(), '')
        status, sites_after, _, _ = self.http(
            base, '/api/pilot/sites', headers={'Cookie': cookie})
        self.assertEqual(status, 200)
        self.assertEqual(sites_after['count'], 2)
        self.assertEqual(sorted(item['site_id'] for item in sites_after['items']),
                         sorted([SITE_ID, RECOVERED_SITE_ID]))

    def test_auth_storage_failure_readiness_degrades_and_recovers_safely(self):
        data_dir, service, base = self.start_service()
        csrf = self.csrf(base)
        cookie = self.login(base, csrf)
        status, sites, _, _ = self.http(base, '/api/pilot/sites',
                                       headers={'Cookie': cookie})
        self.assertEqual(status, 200)
        self.assertEqual(sites['items'][0]['site_id'], SITE_ID)
        auth_path = data_dir / 'auth.sqlite3'
        auth_before = auth_path.read_bytes()
        pilot_before = (data_dir / 'pilot.sqlite3').read_bytes()
        auth_corrupt = AUTH_CORRUPT_MARKER.encode('utf-8')
        auth_path.write_bytes(auth_corrupt)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            status_h, health, _, _ = self.http(base, '/api/health')
            status_r, ready_fail, headers_r, raw_r = self.http(
                base, '/api/ready')
            status_login, login_fail, headers_l, raw_l = self.http(
                base, '/api/pilot/login', method='POST',
                body={'email': EMAIL, 'password': PASSWORD},
                headers={'Origin': base, 'X-AtlasIQ-Token': csrf})
        log_text = stderr.getvalue()
        self.assertEqual(status_h, 200)
        self.assertEqual(health, {'service': 'AtlasIQ mining demo',
                                  'status': 'ok', 'mode': 'synthetic'})
        self.assertEqual(status_r, 503)
        self.assertEqual(set(ready_fail),
                         {'service', 'status', 'mode', 'checks', 'request_id'})
        self.assertEqual(ready_fail['status'], 'not_ready')
        self.assertEqual(ready_fail['checks'], {
            'auth_store': 'failed', 'pilot_store': 'ok',
            'ledger': 'not_checked'})
        self.assert_request_id_matches(ready_fail, headers_r)
        self.assert_common_json_error(
            status_login, login_fail, headers_l, raw_l,
            'Sign-in is temporarily unavailable', log_text=log_text)
        self.assertEqual(auth_path.read_bytes(), auth_corrupt)
        self.assertEqual((data_dir / 'pilot.sqlite3').read_bytes(), pilot_before)
        self.assertEqual([json.loads(line) for line in log_text.splitlines()
                          if line.strip()], [
            {'request_id': headers_r['X-Request-ID'], 'route': '/api/ready',
             'status': 503, 'error_class': 'StorageUnavailable'},
            {'request_id': headers_l['X-Request-ID'], 'route': '/api/pilot/login',
             'status': 503, 'error_class': 'CredentialRotationUnavailable'},
        ])
        # Restore auth bytes: readiness and login recover without restart.
        auth_path.write_bytes(auth_before)
        status, ready_ok, _, _ = self.http(base, '/api/ready')
        self.assertEqual(status, 200)
        self.assertEqual(ready_ok['status'], 'ready')
        self.assertEqual(ready_ok['checks'], {
            'auth_store': 'ok', 'pilot_store': 'ok', 'ledger': 'not_checked'})
        cookie_after = self.login(base, csrf)
        status, session, _, _ = self.http(base + '', '/api/pilot/session',
                                          headers={'Cookie': cookie_after})
        self.assertEqual(status, 200)
        self.assertEqual(session['principal']['email'], EMAIL)


if __name__ == '__main__':
    unittest.main()
