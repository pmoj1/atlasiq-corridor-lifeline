"""A52 cross-lane integration check on the merged tree (synthetic loopback only).

Starts the real local pilot-only mining_server subprocess against a disposable
temp data directory, then drives the real `scripts/atlasiq` CLI through the
A50 JSON CSRF bootstrap (primary `/api/pilot/csrf`), login, CSV import and A49
duplicate re-import reporting, A45 pagination (`limit`/`offset`), export,
audit, and logout. Direct loopback HTTP checks use the CLI session cookie to
exercise explicit `limit`/`offset` on readings/audit (the CLI currently exposes
`readings list --limit` and default `audit`; explicit offset/audit flags are a
documented residual CLI gap, not a backend failure). No network beyond
loopback, no third-party packages, no real/customer data, no secrets printed.
"""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from corridor_lifeline.tenant_auth import TenantAuthStore

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed'
)
EMAIL = 'a52-synthetic@example.invalid'


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def open_get(url, headers=None):
    opener = build_opener(ProxyHandler({}))
    request = Request(url, headers=headers or {}, method='GET')
    try:
        with opener.open(request, timeout=10) as response:
            return response.status, response.headers, response.read()
    except HTTPError as exc:
        return exc.code, exc.headers, exc.read()
    except URLError as exc:
        if isinstance(getattr(exc, 'reason', None), OSError):
            return None, {}, b''
        raise


class A52CrossLaneIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a52-')
        cls.root = Path(cls.tmp.name)
        cls.data_dir = cls.root / 'data'
        cls.home_dir = cls.root / 'home'
        cls.sessions_dir = cls.root / 'sessions'
        for directory in (cls.data_dir, cls.home_dir, cls.sessions_dir):
            directory.mkdir(mode=0o700)
        cls.password = secrets.token_urlsafe(24)
        cls.server = None
        try:
            store = TenantAuthStore(str(cls.data_dir / 'auth.sqlite3'), iterations=1000)
            try:
                cls.tenant_id = store.create_tenant('A52 Synthetic Tenant')
                cls.user_id = store.create_user(
                    cls.tenant_id, EMAIL, cls.password, 'member')
            finally:
                store.close()
            cls.port = free_port()
            cls.base_url = f'http://127.0.0.1:{cls.port}'
            env = {
                'HOME': str(cls.home_dir), 'LANG': 'C.UTF-8',
                'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(REPO),
                'ATLASIQ_DATA_DIR': str(cls.data_dir),
                'ATLASIQ_PILOT_ONLY': 'true',
                'ATLASIQ_CLOUD_AUTO_AI': 'false',
                'ATLASIQ_ACCESS_TOKEN': '', 'ATLASIQ_PUBLIC_ORIGIN': '',
                'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
                'NO_PROXY': '*', 'no_proxy': '*',
            }
            cls.server = subprocess.Popen(
                [sys.executable, '-m', 'corridor_lifeline.mining_server',
                 '--host', '127.0.0.1', '--port', str(cls.port)],
                cwd=str(REPO), env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if cls.server.poll() is not None:
                    raise RuntimeError('pilot server exited before readiness')
                status, _headers, raw = open_get(cls.base_url + '/api/health')
                if status == 200:
                    try:
                        if json.loads(raw.decode('utf-8')).get('status') == 'ok':
                            break
                    except ValueError:
                        pass
                time.sleep(0.05)
            else:
                raise RuntimeError('pilot server did not become ready')
        except Exception:
            cls._stop_server()
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls._stop_server()
        cls.tmp.cleanup()

    @classmethod
    def _stop_server(cls):
        process = getattr(cls, 'server', None)
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def cli_env(self, session_name='a52.json'):
        return {
            'HOME': str(self.home_dir), 'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1', 'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': self.base_url,
            'ATLASIQ_SESSION_FILE': str(self.sessions_dir / session_name),
        }

    def run_cli(self, *args, input_text=None, session_name='a52.json'):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=self.cli_env(session_name), cwd=str(REPO), timeout=60)

    def assert_cli_ok(self, result, label):
        self.assertEqual(result.returncode, 0,
                         f'{label} exited {result.returncode}: {result.stderr[:400]}')
        self.assertNotIn('Traceback', result.stderr)

    def test_cli_json_csrf_duplicate_reimport_pagination_export_logout_on_real_server(self):
        # 1. Public JSON CSRF bootstrap on the real pilot-only server: same
        # token as /pilot HTML meta, no cookie/auth required.
        status, headers, raw = open_get(self.base_url + '/api/pilot/csrf')
        self.assertEqual(status, 200)
        self.assertNotIn('Set-Cookie', headers)
        bootstrap = json.loads(raw.decode('utf-8'))
        self.assertEqual(set(bootstrap), {'csrf_token'})
        token = bootstrap['csrf_token']
        self.assertRegex(token, r'^[A-Za-z0-9_-]{43}$')
        status_html, _headers, html = open_get(self.base_url + '/pilot')
        self.assertEqual(status_html, 200)
        self.assertIn(f'name="atlasiq-token" content="{token}"', html.decode('utf-8'))
        self.assertEqual(open_get(self.base_url + '/api/v1/sites')[0], 404)
        self.assertEqual(open_get(self.base_url + '/office/')[0], 404)

        # 2. CLI login uses the JSON CSRF bootstrap primary path on the real
        # server; session file is private and output leaks neither secrets nor CSRF.
        login = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            input_text=self.password + '\n')
        self.assert_cli_ok(login, 'login')
        login_payload = json.loads(login.stdout)
        self.assertEqual(login_payload['status'], 'authenticated')
        self.assertEqual(login_payload['principal']['tenant_id'], self.tenant_id)
        self.assertNotIn(self.password, login.stdout + login.stderr)
        self.assertNotIn(token, login.stdout + login.stderr)
        session_file = self.sessions_dir / 'a52.json'
        self.assertTrue(session_file.is_file())
        self.assertEqual(stat.S_IMODE(session_file.stat().st_mode), 0o600)
        session_cookie = json.loads(session_file.read_text(encoding='utf-8'))['session_cookie']
        self.assertNotIn(session_cookie, login.stdout + login.stderr)

        # 3. CLI CSV import + duplicate re-import reporting (A49): first import
        # stores 3 rows; exact re-import stores 0 and reports 3 duplicate rows.
        rows = [
            ('site-a52-a', '2020-01-01T00:01:00+00:00', 500000, 185000, 4200, 50000),
            ('site-a52-a', '2020-01-01T00:02:00+00:00', 500000, 180000, 4200, 50000),
            ('site-a52-b', '2020-01-01T00:03:00+00:00', 400000, 150000, 3000, 40000),
        ]
        csv_path = self.root / 'a52-synthetic.csv'
        csv_path.write_text('\n'.join([
            CSV_HEADER,
            *[','.join(str(value) for value in row) + ',,,no' for row in rows],
        ]) + '\n', encoding='utf-8')
        first = self.run_cli('import', str(csv_path), '--json')
        self.assert_cli_ok(first, 'first import')
        first_payload = json.loads(first.stdout)
        self.assertEqual(first_payload['imported'], 3)
        self.assertEqual(first_payload['duplicates'], [])
        self.assertEqual(first_payload['sites'], ['site-a52-a', 'site-a52-b'])
        self.assertEqual(first_payload['row_errors'], [])
        first_ids = [item['id'] for item in first_payload['readings']]
        self.assertEqual(len(first_ids), 3)
        self.assertNotIn(token, first.stdout + first.stderr)

        second = self.run_cli('import', str(csv_path), '--json')
        self.assert_cli_ok(second, 'duplicate re-import')
        second_payload = json.loads(second.stdout)
        self.assertEqual(second_payload['imported'], 0)
        self.assertEqual(second_payload['sites'], [])
        self.assertEqual(second_payload['readings'], [])
        self.assertEqual(len(second_payload['duplicates']), 3)
        self.assertEqual([item['row'] for item in second_payload['duplicates']], [2, 3, 4])
        self.assertEqual([item['existing_reading_id'] for item in second_payload['duplicates']],
                         first_ids)
        self.assertEqual([item['site_id'] for item in second_payload['duplicates']],
                         ['site-a52-a', 'site-a52-a', 'site-a52-b'])
        self.assertNotIn(token, second.stdout + second.stderr)

        # 4. CLI readings list --limit (A45) and audit default; explicit
        # limit/offset pagination via real loopback HTTP using the CLI cookie.
        readings_all = self.run_cli('readings', 'list', '--json')
        self.assert_cli_ok(readings_all, 'readings list')
        all_payload = json.loads(readings_all.stdout)
        self.assertEqual(all_payload['count'], 3)
        all_ids = [item['id'] for item in all_payload['items']]
        self.assertEqual(set(all_ids), set(first_ids))
        limited = self.run_cli('readings', 'list', '--limit', '2', '--json')
        self.assert_cli_ok(limited, 'readings list limit')
        limited_payload = json.loads(limited.stdout)
        self.assertEqual(limited_payload['count'], 2)
        self.assertEqual([item['id'] for item in limited_payload['items']], all_ids[:2])
        self.assertNotIn(token, limited.stdout + limited.stderr)

        def api_get(path):
            connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
            try:
                connection.request('GET', path,
                                   headers={'Cookie': f'atlasiq_pilot_session={session_cookie}'})
                response = connection.getresponse()
                body = response.read()
                return response.status, json.loads(body.decode('utf-8'))
            finally:
                connection.close()

        status, page = api_get('/api/pilot/readings?limit=2&offset=1')
        self.assertEqual(status, 200)
        self.assertEqual(page['count'], 2)
        self.assertEqual([item['id'] for item in page['items']], all_ids[1:3])
        self.assertEqual({item['tenant_id'] for item in page['items']}, {self.tenant_id})
        status, beyond = api_get('/api/pilot/readings?limit=5&offset=100000')
        self.assertEqual((status, beyond), (200, {'items': [], 'count': 0}))
        status, invalid = api_get('/api/pilot/readings?limit=501&offset=0')
        self.assertEqual(status, 422)
        self.assertEqual(invalid['error'], 'Invalid limit; use an integer from 1 to 500')

        audit = self.run_cli('audit', '--json')
        self.assert_cli_ok(audit, 'audit')
        audit_payload = json.loads(audit.stdout)
        self.assertEqual(set(audit_payload), {'items', 'auth_entries'})
        actions = [item['action'] for item in audit_payload['items']]
        self.assertEqual(actions.count('reading_csv_import'), 3)
        self.assertEqual(actions.count('csv_import_duplicates_skipped'), 1)
        self.assertEqual(actions[:1], ['csv_import_duplicates_skipped'])
        self.assertEqual({item['tenant_id'] for item in audit_payload['items']},
                         {self.tenant_id})
        audit_ids = [item['id'] for item in audit_payload['items']]
        self.assertTrue(any(entry.get('event') == 'login_succeeded'
                            for entry in audit_payload['auth_entries']))
        status, audit_page = api_get('/api/pilot/audit?limit=2&offset=1')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in audit_page['items']], audit_ids[1:3])
        self.assertEqual(audit_page['auth_entries'], audit_payload['auth_entries'])
        status, invalid_audit = api_get('/api/pilot/audit?limit=0')
        self.assertEqual(status, 422)
        self.assertEqual(invalid_audit['error'], 'Invalid limit; use an integer from 1 to 500')
        self.assertNotIn(token, audit.stdout + audit.stderr)

        # 5. CLI export reflects the 3 stored rows (no duplicate inflation) and
        # logout revokes the session server-side.
        export = self.run_cli('export', '--json')
        self.assert_cli_ok(export, 'export')
        export_payload = json.loads(export.stdout)
        self.assertEqual(export_payload['row_count'], 3)
        self.assertEqual(export_payload['filename'], 'atlasiq-all-sites-readings.csv')
        exported_sites = [line.split(',')[0] for line in
                          export_payload['csv'].splitlines()[1:] if line.strip()]
        self.assertEqual(sorted(exported_sites), ['site-a52-a', 'site-a52-a', 'site-a52-b'])
        self.assertNotIn(token, export.stdout + export.stderr)

        logout = self.run_cli('logout', '--json')
        self.assert_cli_ok(logout, 'logout')
        logout_payload = json.loads(logout.stdout)
        self.assertEqual(logout_payload['status'], 'signed_out')
        self.assertTrue(logout_payload['server_revoked'])
        self.assertFalse(session_file.exists())
        status, revoked = api_get('/api/pilot/session')
        self.assertEqual(status, 401)
        self.assertIn('Sign in', revoked['error'])
        after = self.run_cli('sites', '--json')
        self.assertEqual(after.returncode, 4)
        self.assertNotIn(self.password, after.stdout + after.stderr)
        self.assertNotIn(token, after.stdout + after.stderr)

        # 6. OpenAPI drift invariants for the merged tree: 27 paths / 30 ops
        # including public GET /api/pilot/csrf, matching CLI used above.
        spec = json.loads((REPO / 'docs' / 'api' / 'pilot-openapi.json').read_text())
        operations = {(method, path) for path, item in spec['paths'].items()
                      for method in ('get', 'post', 'delete', 'put', 'patch', 'head', 'options')
                      if method in item}
        self.assertEqual(len(spec['paths']), 27)
        self.assertEqual(len(operations), 30)
        self.assertIn(('get', '/api/pilot/csrf'), operations)
        self.assertEqual(spec['paths']['/api/pilot/csrf']['get']['security'], [])


if __name__ == '__main__':
    unittest.main()
