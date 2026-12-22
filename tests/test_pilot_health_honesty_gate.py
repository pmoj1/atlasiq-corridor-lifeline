"""A578 pilot health/readiness honesty gate.

Synthetic temp private SQLite + loopback HTTP only. No real accounts, data,
secrets, customers, email, provider/LLM calls or live network.

Proves actual behaviour read-only (no production edit needed unless a genuine
secret-leak/false-ready bug is reproduced):
- fixed public ``GET /api/health`` liveness and ``GET /api/ready`` readiness
  response shapes expose no secrets, data-dir/filesystem paths, database
  filenames, Python/SQLite/package versions or tenant data;
- health/readiness are tenant-agnostic: identical bodies with no session,
  tenant A/B cookies, forged cookies or tenant-confusion query params, and
  health/readiness reads do not mutate auth/pilot/store files;
- ``/api/ready`` honestly returns fixed 503 ``not_ready`` with failed
  ``auth_store``/``pilot_store`` checks when the data directory or either DB
  is unavailable, while liveness ``/api/health`` stays fixed 200, and readiness
  recovers without restart when the original path is restored;
- failures do not recreate/mutate DB bytes or leak paths/filenames/stack text.
**NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

TOKEN = 'synthetic-a578-access-token-DO-NOT-LEAK-1'
TENANT_A_NAME = 'Synthetic A578 Alpha Tenant DO-NOT-LEAK'
TENANT_B_NAME = 'Synthetic A578 Bravo Tenant DO-NOT-LEAK'
EMAIL_A = 'synthetic.a578.alpha@example.invalid'
EMAIL_B = 'synthetic.a578.bravo@example.invalid'
PASSWORD_A = 'synthetic-a578-alpha-password-DO-NOT-LEAK'
PASSWORD_B = 'synthetic-a578-bravo-password-DO-NOT-LEAK'
SITE_A = 'synthetic-a578-alpha-site-DO-NOT-LEAK'
SITE_B = 'synthetic-a578-bravo-site-DO-NOT-LEAK'
PUBLIC_ORIGIN = 'https://pilot-a578-synthetic.invalid'
CORRUPT_MARKER = 'SYNTHETIC-A578-UNAVAILABLE-PAYLOAD-DO-NOT-LEAK'
REQUEST_ID_RE = __import__('re').compile(r'^[0-9a-f]{32}$')
READING = {
    'unit_id': 'synthetic-a578-unit',
    'site_id': SITE_A,
    'measured_at': '2026-12-23T00:00:00+00:00',
    'tank_capacity_l': 500000,
    'fuel_level_l': 185432,
    'burn_lph': 4211,
    'reserve_l': 50000,
}


def file_snapshot(root):
    root = Path(root)
    if not root.exists():
        return {}
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob('*')) if path.is_file()
    }


class PilotHealthHonestyGateTests(unittest.TestCase):
    def start_service(self):
        tmp = tempfile.TemporaryDirectory(prefix='a578-health-')
        self.addCleanup(tmp.cleanup)
        data_dir = Path(tmp.name) / 'data'
        data_dir.mkdir(mode=0o700)
        service = MiningService(
            str(data_dir), TOKEN, pilot_only=True, auth_iterations=1000,
            public_origin=PUBLIC_ORIGIN)
        self.addCleanup(service.close)
        tenant_a = service.auth.create_tenant(TENANT_A_NAME)
        tenant_b = service.auth.create_tenant(TENANT_B_NAME)
        service.auth.create_user(
            tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        service.auth.create_user(
            tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        service.pilot_store.insert_readings(
            tenant_a, [dict(READING)], actor=EMAIL_A, source='manual')
        reading_b = dict(READING)
        reading_b['site_id'] = SITE_B
        reading_b['fuel_level_l'] = 199999
        service.pilot_store.insert_readings(
            tenant_b, [reading_b], actor=EMAIL_B, source='manual')
        server = ThreadingHTTPServer(
            ('127.0.0.1', 0), service.handler())
        thread = threading.Thread(
            target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self._stop_server, server, thread)
        return (data_dir, service, f'http://127.0.0.1:{server.server_port}',
                tenant_a, tenant_b)

    @staticmethod
    def _stop_server(server, thread):
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)

    def request(self, base, path, *, cookie='', query=''):
        headers = {}
        if cookie:
            headers['Cookie'] = cookie
        req = Request(base + path + query, headers=headers, method='GET')
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            try:
                response = urlopen(req, timeout=10)
            except HTTPError as exc:
                response = exc
            raw = response.read()
            status = response.status
            response_headers = response.headers
        content_type = response_headers.get('Content-Type') or ''
        if 'json' in content_type and raw:
            payload = json.loads(raw.decode('utf-8'))
        else:
            payload = None
        return status, payload, response_headers, raw, stderr.getvalue()

    def assert_no_markers(self, value, markers, label=''):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in markers:
            if marker:
                self.assertNotIn(str(marker), text, f'{label}: leak marker')

    def credential_markers(self, service, data_dir, tenant_a, tenant_b,
                           email_a=EMAIL_A, email_b=EMAIL_B,
                           password_a=PASSWORD_A, password_b=PASSWORD_B):
        return (
            TOKEN, service.csrf, PUBLIC_ORIGIN, str(data_dir),
            TENANT_A_NAME, TENANT_B_NAME, tenant_a, tenant_b,
            email_a, email_b, password_a, password_b,
            SITE_A, SITE_B, 'pilot.sqlite3', 'auth.sqlite3', 'mining.sqlite3',
            'synthetic-a578-unit', '185432', '199999', CORRUPT_MARKER,
            'Python/', 'Python', 'BaseHTTP', sys.version.split()[0],
            sqlite3.sqlite_version, 'SQLite', 'sqlite3',
            'Traceback', 'File "', 'OperationalError', 'DatabaseError',
            'corridor_lifeline/',
        )

    def test_health_and_ready_fixed_shapes_no_secrets_paths_versions(self):
        data_dir, service, base, tenant_a, tenant_b = self.start_service()
        markers = self.credential_markers(
            service, data_dir, tenant_a, tenant_b)
        expected_health = {
            'service': 'AtlasIQ mining demo',
            'status': 'ok',
            'mode': 'synthetic',
        }
        expected_ready = {
            'service': 'AtlasIQ',
            'status': 'ready',
            'mode': 'pilot',
            'checks': {
                'auth_store': 'ok',
                'pilot_store': 'ok',
                'ledger': 'not_checked',
            },
        }
        status_h, health, headers_h, raw_h, err_h = self.request(
            base, '/api/health')
        self.assertEqual(status_h, 200, health)
        self.assertEqual(health, expected_health)
        self.assertEqual(set(health), {'service', 'status', 'mode'})
        self.assertEqual(headers_h.get('Server'), 'AtlasIQ')
        self.assertIsNone(headers_h.get('X-Powered-By'))
        self.assertRegex(headers_h.get('X-Request-ID') or '', REQUEST_ID_RE)
        self.assertEqual(headers_h.get('Cache-Control'), 'no-store')
        self.assertIn('application/json',
                      headers_h.get('Content-Type') or '')
        self.assertNotIn('Set-Cookie', headers_h)
        self.assertIn('max-age=31536000', headers_h.get(
            'Strict-Transport-Security') or '')
        self.assertEqual(err_h, '')
        self.assert_no_markers(health, markers, 'health')
        self.assert_no_markers(raw_h.decode('utf-8'), markers, 'health-raw')
        self.assert_no_markers(
            json.dumps(dict(headers_h)), markers, 'health-headers')

        status_r, ready, headers_r, raw_r, err_r = self.request(
            base, '/api/ready')
        self.assertEqual(status_r, 200, ready)
        self.assertEqual(ready, expected_ready)
        self.assertEqual(set(ready), {
            'service', 'status', 'mode', 'checks'})
        self.assertEqual(ready['checks'], {
            'auth_store': 'ok', 'pilot_store': 'ok', 'ledger': 'not_checked'})
        self.assertEqual(headers_r.get('Server'), 'AtlasIQ')
        self.assertIsNone(headers_r.get('X-Powered-By'))
        self.assertRegex(headers_r.get('X-Request-ID') or '', REQUEST_ID_RE)
        self.assertNotIn('request_id', ready)
        self.assertEqual(headers_r.get('Cache-Control'), 'no-store')
        self.assertNotIn('Set-Cookie', headers_r)
        self.assertEqual(err_r, '')
        for marker in markers:
            self.assertNotIn(marker, raw_r.decode('utf-8'))
            self.assertNotIn(marker, json.dumps(dict(headers_r)))
        # No version/schema/python/sqlite/path keys or values in either body.
        for label, payload in (('health', health), ('ready', ready)):
            for forbidden_key in (
                    'version', 'versions', 'python', 'Python', 'sqlite',
                    'SQLite', 'schema', 'user_version', 'path', 'data_dir',
                    'database', 'git', 'commit', 'build'):
                self.assertNotIn(forbidden_key, payload, label)
        # Service-level diagnostics are not an HTTP response, but audit that
        # they also do not expose values/paths/tenant data/versions.
        diagnostics = service.pilot_readiness_diagnostics()
        self.assert_no_markers(json.dumps(diagnostics), markers,
                               'diagnostics')
        self.assertEqual(diagnostics['verdict'], 'ready')

    def test_health_ready_tenant_agnostic_no_cross_tenant_data_or_mutation(self):
        data_dir, service, base, tenant_a, tenant_b = self.start_service()
        token_a, _principal_a = service.auth.authenticate(EMAIL_A, PASSWORD_A)
        token_b, _principal_b = service.auth.authenticate(EMAIL_B, PASSWORD_B)
        cookie_a = f'atlasiq_pilot_session={token_a}'
        cookie_b = f'atlasiq_pilot_session={token_b}'
        forged = 'atlasiq_pilot_session=forged-synthetic-a578-session'
        baseline = {
            path: self.request(base, path)[1]
            for path in ('/api/health', '/api/ready')
        }
        markers = self.credential_markers(
            service, data_dir, tenant_a, tenant_b)
        markers = (*markers, token_a, token_b, cookie_a, cookie_b, forged)
        snapshot = file_snapshot(data_dir)
        cases = (
            ('', ''),
            (cookie_a, ''),
            (cookie_b, ''),
            (forged, ''),
            (cookie_a, f'?tenant_id={tenant_b}&principal_tenant={tenant_b}'),
            (cookie_b, f'?tenant_id={tenant_a}&token={TOKEN}'),
            ('', f'?tenant_id={tenant_a}&site_id={SITE_A}'),
        )
        for path in ('/api/health', '/api/ready'):
            for cookie, query in cases:
                with self.subTest(path=path, cookie=bool(cookie), query=query):
                    status, payload, headers, raw, stderr = self.request(
                        base, path, cookie=cookie, query=query)
                    self.assertEqual(status, 200, payload)
                    self.assertEqual(payload, baseline[path])
                    self.assertNotIn('Set-Cookie', headers)
                    self.assertEqual(stderr, '')
                    self.assert_no_markers(payload, markers, path)
                    self.assert_no_markers(
                        raw.decode('utf-8'), markers, path)
                    self.assert_no_markers(
                        json.dumps(dict(headers)), markers, path)
                    self.assertNotIn(tenant_a, raw.decode('utf-8'))
                    self.assertNotIn(tenant_b, raw.decode('utf-8'))
                    self.assertNotIn(EMAIL_A, raw.decode('utf-8'))
                    self.assertNotIn(EMAIL_B, raw.decode('utf-8'))
        # Health/readiness requests append no DB rows or file mutations.
        self.assertEqual(file_snapshot(data_dir), snapshot)
        # Diagnostics remains tenant-agnostic too.
        diagnostics = service.pilot_readiness_diagnostics()
        self.assert_no_markers(json.dumps(diagnostics), markers,
                               'diagnostics')

    def test_ready_not_ready_when_db_or_data_dir_unavailable_and_recovers(self):
        data_dir, service, base, tenant_a, tenant_b = self.start_service()
        markers = self.credential_markers(
            service, data_dir, tenant_a, tenant_b)
        expected_health = {
            'service': 'AtlasIQ mining demo',
            'status': 'ok',
            'mode': 'synthetic',
        }
        expected_ready = {
            'service': 'AtlasIQ',
            'status': 'ready',
            'mode': 'pilot',
            'checks': {
                'auth_store': 'ok',
                'pilot_store': 'ok',
                'ledger': 'not_checked',
            },
        }
        self.assertEqual(
            self.request(base, '/api/ready')[1], expected_ready)

        pilot_path = data_dir / 'pilot.sqlite3'
        auth_path = data_dir / 'auth.sqlite3'
        pilot_bytes = pilot_path.read_bytes()
        auth_bytes = auth_path.read_bytes()
        offline_dir = data_dir.with_name('data-a578-offline')
        scenarios = (
            ('pilot_db_missing', pilot_path,
             {'auth_store': 'ok', 'pilot_store': 'failed',
              'ledger': 'not_checked'}),
            ('auth_db_missing', auth_path,
             {'auth_store': 'failed', 'pilot_store': 'ok',
              'ledger': 'not_checked'}),
            ('data_dir_missing', data_dir,
             {'auth_store': 'failed', 'pilot_store': 'failed',
              'ledger': 'not_checked'}),
        )
        for label, target, expected_checks in scenarios:
            with self.subTest(scenario=label):
                if label == 'data_dir_missing':
                    target.rename(offline_dir)
                    moved = offline_dir
                    self.assertFalse(data_dir.exists())
                else:
                    moved = target.with_name(target.name + '.a578-offline')
                    target.rename(moved)
                    self.assertFalse(target.exists())
                try:
                    before = file_snapshot(moved)
                    status_h, health, headers_h, raw_h, err_h = self.request(
                        base, '/api/health')
                    status_r, ready, headers_r, raw_r, err_r = self.request(
                        base, '/api/ready')
                    self.assertEqual(status_h, 200, health)
                    self.assertEqual(health, expected_health)
                    self.assertEqual(headers_h.get('Server'), 'AtlasIQ')
                    self.assertEqual(err_h, '')
                    self.assertEqual(status_r, 503, ready)
                    self.assertEqual(set(ready), {
                        'service', 'status', 'mode', 'checks', 'request_id'})
                    self.assertEqual(ready['service'], 'AtlasIQ')
                    self.assertEqual(ready['status'], 'not_ready')
                    self.assertEqual(ready['mode'], 'pilot')
                    self.assertEqual(ready['checks'], expected_checks)
                    self.assertNotIn('error', ready)
                    self.assertEqual(
                        ready['request_id'], headers_r['X-Request-ID'])
                    self.assertRegex(ready['request_id'], REQUEST_ID_RE)
                    self.assertNotIn('Set-Cookie', headers_r)
                    self.assertEqual(headers_r.get('Server'), 'AtlasIQ')
                    # Exact safe log: no path/filename/secret/stack/tenant.
                    log_lines = [line for line in err_r.splitlines()
                                 if line.strip()]
                    self.assertEqual(len(log_lines), 1, err_r)
                    self.assertEqual(json.loads(log_lines[0]), {
                        'request_id': headers_r['X-Request-ID'],
                        'route': '/api/ready',
                        'status': 503,
                        'error_class': 'StorageUnavailable'})
                    for marker in markers:
                        self.assertNotIn(marker, raw_r.decode('utf-8'))
                        self.assertNotIn(marker, raw_h.decode('utf-8'))
                        self.assertNotIn(marker, err_r)
                        self.assertNotIn(marker, json.dumps(dict(headers_r)))
                    self.assertNotIn(str(moved), raw_r.decode('utf-8'))
                    self.assertNotIn(str(data_dir), raw_r.decode('utf-8'))
                    self.assertNotIn('sqlite', raw_r.decode('utf-8').lower())
                    self.assertNotIn('Traceback', err_r)
                    self.assertNotIn('pilot.sqlite3', raw_r.decode('utf-8'))
                    self.assertNotIn('auth.sqlite3', raw_r.decode('utf-8'))
                    # Readiness never recreates/mutates moved DB/data-dir files.
                    self.assertEqual(file_snapshot(moved), before)
                    if label == 'data_dir_missing':
                        self.assertFalse(data_dir.exists())
                finally:
                    if label == 'data_dir_missing':
                        if offline_dir.exists():
                            offline_dir.rename(data_dir)
                    else:
                        if moved.exists():
                            moved.rename(target)
                status_r2, ready2, headers_r2, raw_r2, err_r2 = self.request(
                    base, '/api/ready')
                self.assertEqual(status_r2, 200, ready2)
                self.assertEqual(ready2, expected_ready)
                self.assertEqual(err_r2, '')
                self.assertEqual(pilot_path.read_bytes(), pilot_bytes)
                self.assertEqual(auth_path.read_bytes(), auth_bytes)
        # Missing files were restored unchanged; no readiness files created.
        self.assertEqual(
            sorted(p.name for p in data_dir.iterdir()
                   if p.name in ('auth.sqlite3', 'pilot.sqlite3')),
            ['auth.sqlite3', 'pilot.sqlite3'])


if __name__ == '__main__':
    unittest.main()
