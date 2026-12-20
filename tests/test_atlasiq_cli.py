"""Fake-server tests for the stdlib-only AtlasIQ CLI (A10).

All fixtures are local, synthetic test data. No network beyond loopback.
"""
import ast
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / 'scripts' / 'atlasiq'
EMAIL = 'pilot@example.com'
PASSWORD = 'correct-horse-12'
CSRF = 'fake-csrf-token'
GOOD_TOKEN = 'fake-session-token-1'
PRINCIPAL = {
    'user_id': 'usr_fake1234',
    'tenant_id': 'ten_fake1234',
    'email': EMAIL,
    'role': 'admin',
}
READING = {
    'site_id': 'site-a',
    'measured_at': '2026-12-18T06:00:00+08:00',
    'tank_capacity_l': 500000,
    'fuel_level_l': 185000,
    'burn_lph': 4200,
    'reserve_l': 50000,
    'next_delivery_at': None,
    'next_delivery_l': None,
    'delivery_confirmed': False,
}
RUNWAY = {
    'site_id': 'site-a',
    'tenant_id': 'ten_fake1234',
    'reading_id': 'rd_fake1234',
    'measured_at': '2026-12-18T06:00:00+08:00',
    'imported_at': '2026-12-18T06:01:00+00:00',
    'measured_by': EMAIL,
    'source': 'manual',
    'stale': False,
    'future_clock_skew': False,
    'as_of': '2026-12-18T06:02:00+00:00',
    'runway': {
        'hours_to_reserve': 32.14,
        'hours_to_empty': 44.05,
        'already_below_reserve': False,
        'assumptions': {
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
            'measured_at': '2026-12-18T06:00:00+08:00',
            'confirmed_delivery_counted': False,
        },
    },
}
CSV_TEXT = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed\n'
    'site-b,2026-12-18T07:00:00+08:00,400000,150000,3000,40000,,,no\n'
    'site-b,2026-12-18T08:00:00+08:00,400000,148000,3000,40000,,,no\n'
)


class FakeAtlasIQHandler(BaseHTTPRequestHandler):
    server_version = 'AtlasIQ'

    def log_message(self, fmt, *args):
        return

    @property
    def fake(self):
        return self.server.fake

    def _send(self, status, payload=None, *, raw=None, content_type='application/json',
              set_cookie=None, extra_headers=None):
        if raw is None:
            raw = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(raw)))
        if set_cookie:
            self.send_header('Set-Cookie', set_cookie)
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def _record(self, method):
        self.fake.requests.append({
            'method': method,
            'path': self.path,
            'has_cookie': 'atlasiq_pilot_session=' in (self.headers.get('Cookie') or ''),
            'has_csrf': self.headers.get('X-AtlasIQ-Token') == CSRF,
            'origin': self.headers.get('Origin'),
            'host': self.headers.get('Host'),
        })

    def _valid_host(self):
        return self.headers.get('Host') == urlsplit(self.fake.base_url).netloc

    def _guarded(self):
        return (self._valid_host()
                and self.headers.get('Origin') == self.fake.base_url
                and self.headers.get('X-AtlasIQ-Token') == CSRF)

    def _authorized(self):
        cookie = self.headers.get('Cookie') or ''
        for part in cookie.split(';'):
            name, _, value = part.strip().partition('=')
            if name == 'atlasiq_pilot_session' and value in self.fake.tokens:
                return True
        return False

    def _json_body(self):
        if self.headers.get_content_type() != 'application/json':
            self._send(400, {'error': 'Send a bounded JSON body'})
            return None
        try:
            size = int(self.headers.get('Content-Length', '0'))
            raw = self.rfile.read(size)
            body = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            self._send(400, {'error': 'Invalid JSON'})
            return None
        if not isinstance(body, dict):
            self._send(400, {'error': 'Expected an object'})
            return None
        return body

    def do_GET(self):
        self._record('GET')
        if not self._valid_host():
            return self._send(403, {'error': 'Host not allowed'})
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == '/api/health':
            return self._send(200, {'service': 'AtlasIQ mining demo',
                                    'status': 'ok', 'mode': 'synthetic'})
        if path == '/pilot':
            html = f'<html><head><meta name="atlasiq-token" content="{CSRF}"></head></html>'
            return self._send(200, raw=html.encode(), content_type='text/html; charset=utf-8')
        if path == '/api/pilot/csrf' and not getattr(self.fake, 'csrf_endpoint_disabled', False):
            return self._send(200, {'csrf_token': CSRF})
        if path.startswith('/api/pilot/'):
            if not self._authorized():
                return self._send(401, {'error': 'Sign in with a pilot account to continue.'})
            if path == '/api/pilot/session':
                return self._send(200, {'principal': PRINCIPAL})
            if path == '/api/pilot/sites':
                return self._send(200, {'items': [{
                    'site_id': 'site-a', 'reading_count': 1,
                    'latest_measured_at': READING['measured_at'],
                    'latest_imported_at': '2026-12-18T06:01:00+00:00'}], 'count': 1})
            if path == '/api/pilot/readings':
                query = parse_qs(parsed.query)
                items = [dict(READING, id='rd_fake1234', source='manual')]
                if query.get('site_id') and query['site_id'][0] != 'site-a':
                    items = []
                return self._send(200, {'items': items, 'count': len(items)})
            if path == '/api/pilot/audit':
                return self._send(200, {'items': [{
                    'id': 1, 'at': '2026-12-18T06:01:00+00:00',
                    'action': 'reading_manual', 'actor': EMAIL,
                    'entity_id': 'site-a'}], 'auth_entries': [{
                        'at': 1766040000, 'event': 'login', 'user_id': 'usr_fake1234'}]})
            if path == '/api/pilot/export.csv':
                return self._send(
                    200, raw=CSV_TEXT.encode(), content_type='text/csv; charset=utf-8',
                    extra_headers={'Content-Disposition': 'attachment; filename="atlasiq-all-sites-readings.csv"'})
            if path.startswith('/api/pilot/sites/'):
                rest = path[len('/api/pilot/sites/'):]
                parts = rest.split('/')
                if len(parts) == 2 and parts[1] == 'runway':
                    if parts[0] == 'site-a':
                        return self._send(200, RUNWAY)
                    return self._send(404, {'error': 'No ingested readings for this site'})
                if len(parts) == 2 and parts[1] == 'export.csv' and parts[0] == 'site-a':
                    return self._send(
                        200, raw=CSV_TEXT.encode(), content_type='text/csv; charset=utf-8',
                        extra_headers={'Content-Disposition': 'attachment; filename="atlasiq-site-a-readings.csv"'})
                return self._send(404, {'error': 'Not found'})
            return self._send(404, {'error': 'Not found'})
        return self._send(404, {'error': 'Not found'})

    def do_POST(self):
        self._record('POST')
        if not self._valid_host():
            return self._send(403, {'error': 'Host not allowed'})
        if not self._guarded():
            return self._send(403, {'error': 'Same-origin authorization required. Reload the page.'})
        path = urlsplit(self.path).path
        if path == '/api/pilot/login':
            body = self._json_body()
            if body is None:
                return
            if body.get('email') == EMAIL and body.get('password') == PASSWORD:
                self.fake.tokens.add(GOOD_TOKEN)
                return self._send(
                    200, {'status': 'authenticated', 'principal': PRINCIPAL},
                    set_cookie=(f'atlasiq_pilot_session={GOOD_TOKEN}; HttpOnly; '
                                'SameSite=Strict; Path=/; Max-Age=43200'))
            return self._send(401, {'error': 'Invalid email or password'})
        if path == '/api/pilot/logout':
            body = self._json_body()
            if body is None:
                return
            cookie = self.headers.get('Cookie') or ''
            for part in cookie.split(';'):
                name, _, value = part.strip().partition('=')
                if name == 'atlasiq_pilot_session':
                    self.fake.tokens.discard(value)
            return self._send(
                200, {'status': 'signed_out'},
                set_cookie='atlasiq_pilot_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0')
        if not path.startswith('/api/pilot/'):
            return self._send(404, {'error': 'Not found'})
        if not self._authorized():
            return self._send(401, {'error': 'Sign in with a pilot account to continue.'})
        if path == '/api/pilot/readings':
            body = self._json_body()
            if body is None:
                return
            self.fake.writes.append(('reading', body))
            return self._send(201, {
                'reading': dict(body, id='rd_1', source='manual'),
                'audit': {'action': 'reading_manual', 'actor': EMAIL}})
        if path == '/api/pilot/readings/import':
            if self.headers.get_content_type() not in ('text/csv', 'application/csv'):
                return self._send(400, {'error': 'Send a UTF-8 CSV body (Content-Type: text/csv)'})
            size = int(self.headers.get('Content-Length', '0'))
            raw = self.rfile.read(size)
            self.fake.writes.append(('import', raw.decode('utf-8')))
            rows = max(0, len([line for line in raw.decode('utf-8').splitlines()[1:] if line.strip()]))
            return self._send(201, {
                'imported': rows, 'sites': ['site-b'],
                'readings': [], 'row_errors': []})
        return self._send(404, {'error': 'Not found'})


class FakeAtlasIQServer:
    def __init__(self):
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), FakeAtlasIQHandler)
        self.httpd.fake = self
        self.base_url = f'http://127.0.0.1:{self.httpd.server_port}'
        self.requests = []
        self.writes = []
        self.tokens = set()
        self.csrf_endpoint_disabled = False
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class AtlasIQCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.server = FakeAtlasIQServer()
        self.session_file = self.tmp_path / 'private' / 'session.json'
        self.env = os.environ.copy()
        self.env.update({
            'ATLASIQ_URL': self.server.base_url,
            'ATLASIQ_SESSION_FILE': str(self.session_file),
            'PYTHONDONTWRITEBYTECODE': '1',
            'NO_PROXY': '*',
            'no_proxy': '*',
        })

    def tearDown(self):
        self.server.close()
        self.tmp.cleanup()

    def run_cli(self, *args, input_text=None, env_extra=None):
        env = dict(self.env)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            input=input_text, text=True, capture_output=True, env=env, timeout=30)

    def write_session(self, token=GOOD_TOKEN, base_url=None):
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        self.session_file.write_text(json.dumps({
            'base_url': base_url or self.server.base_url,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': token,
            'principal': PRINCIPAL,
            'saved_at': '2026-12-18T06:00:00+00:00',
        }), encoding='utf-8')
        os.chmod(self.session_file, 0o600)
        self.server.tokens.add(token)

    def login(self):
        self.server.tokens.add(GOOD_TOKEN)
        result = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            input_text=PASSWORD + '\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_script_is_stdlib_only_and_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK), 'scripts/atlasiq must be executable')
        text = SCRIPT.read_text(encoding='utf-8')
        self.assertTrue(text.startswith('#!/usr/bin/env python3\n'))
        tree = ast.parse(text)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split('.')[0])
        self.assertTrue(roots <= set(sys.stdlib_module_names),
                        f'non-stdlib imports: {sorted(roots - set(sys.stdlib_module_names))}')
        self.assertNotIn('corridor_lifeline', roots)

    def test_health_and_doctor_ok_unauthenticated_then_authenticated(self):
        health = self.run_cli('health', '--json')
        self.assertEqual(health.returncode, 0, health.stderr)
        self.assertEqual(json.loads(health.stdout)['status'], 'ok')

        before = self.run_cli('doctor', '--json')
        self.assertEqual(before.returncode, 0, before.stderr)
        report = json.loads(before.stdout)
        self.assertTrue(report['server']['reachable'])
        self.assertEqual(report['server']['status'], 'ok')
        self.assertFalse(report['auth']['authenticated'])

        login = self.login()
        self.assertEqual(login.stderr, '')
        login_payload = json.loads(login.stdout)
        self.assertEqual(login_payload['status'], 'authenticated')
        self.assertEqual(login_payload['principal']['email'], EMAIL)
        self.assertNotIn(GOOD_TOKEN, login.stdout)
        self.assertNotIn(PASSWORD, login.stdout)
        self.assertNotIn(GOOD_TOKEN, login.stderr)
        self.assertTrue(self.session_file.is_file())
        self.assertEqual(stat.S_IMODE(self.session_file.stat().st_mode), 0o600)
        try:
            self.session_file.resolve().relative_to(REPO.resolve())
        except ValueError:
            pass
        else:
            self.fail('session file must be outside the repository')

        after = self.run_cli('doctor', '--json')
        self.assertEqual(after.returncode, 0, after.stderr)
        report = json.loads(after.stdout)
        self.assertTrue(report['server']['reachable'])
        self.assertTrue(report['auth']['authenticated'])
        self.assertEqual(report['auth']['principal']['tenant_id'], 'ten_fake1234')

    def test_doctor_unreachable_exit_3(self):
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
        probe.close()
        result = self.run_cli(
            'doctor', '--json', env_extra={'ATLASIQ_URL': f'http://127.0.0.1:{port}'})
        self.assertEqual(result.returncode, 3, result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report['server']['reachable'])
        self.assertFalse(report['auth']['authenticated'])
        self.assertNotIn('Traceback', result.stderr)

    def test_csrf_bootstrap_uses_json_primary_and_html_fallback(self):
        # Primary: documented public JSON endpoint; no cookie/CSRF/Origin sent,
        # and no /pilot HTML scrape occurs.
        result = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            input_text=PASSWORD + '\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(CSRF, result.stdout + result.stderr)
        requests = [(item['method'], item['path']) for item in self.server.requests]
        self.assertIn(('GET', '/api/pilot/csrf'), requests)
        self.assertNotIn(('GET', '/pilot'), requests)
        csrf_request = next(item for item in self.server.requests
                            if item['path'] == '/api/pilot/csrf')
        self.assertFalse(csrf_request['has_cookie'])
        self.assertFalse(csrf_request['has_csrf'])
        self.assertIsNone(csrf_request['origin'])

        # Fallback: an older server without the JSON bootstrap falls back to the
        # public /pilot HTML meta token and still completes login.
        self.server.requests.clear()
        self.server.csrf_endpoint_disabled = True
        result = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            input_text=PASSWORD + '\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(CSRF, result.stdout + result.stderr)
        requests = [(item['method'], item['path']) for item in self.server.requests]
        self.assertIn(('GET', '/api/pilot/csrf'), requests)
        self.assertIn(('GET', '/pilot'), requests)
        fallback = next(item for item in self.server.requests
                        if item['path'] == '/pilot')
        self.assertEqual(fallback['method'], 'GET')
        self.assertFalse(fallback['has_cookie'])
        self.assertFalse(fallback['has_csrf'])
        self.assertIsNone(fallback['origin'])

    def test_login_failure_exit_4_and_no_session_file(self):
        result = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            input_text='wrong-password\n')
        self.assertEqual(result.returncode, 4)
        error = json.loads(result.stderr)
        self.assertIn('Invalid email or password', error['error'])
        self.assertFalse(self.session_file.exists())
        self.assertNotIn(GOOD_TOKEN, result.stdout + result.stderr)

    def test_logout_revokes_and_removes_local_file(self):
        self.login()
        self.assertIn(GOOD_TOKEN, self.server.tokens)
        result = self.run_cli('logout', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload['status'], 'signed_out')
        self.assertNotIn(GOOD_TOKEN, result.stdout + result.stderr)
        self.assertFalse(self.session_file.exists())
        self.assertNotIn(GOOD_TOKEN, self.server.tokens)

    def test_runway_parse_json_and_human(self):
        self.write_session()
        result = self.run_cli('runway', 'site-a', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload['site_id'], 'site-a')
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertFalse(payload['stale'])
        human = self.run_cli('runway', 'site-a')
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn('site-a', human.stdout)
        self.assertIn('32.14', human.stdout)
        self.assertIn('Hours to reserve', human.stdout)
        missing = self.run_cli('runway', 'missing-site', '--json')
        self.assertEqual(missing.returncode, 5)
        self.assertEqual(json.loads(missing.stderr)['status'], 404)
        unauth = self.run_cli('runway', 'site-a', '--json', env_extra={
            'ATLASIQ_SESSION_FILE': str(self.tmp_path / 'absent.json')})
        self.assertEqual(unauth.returncode, 4)
        self.assertIn('Not signed in', json.loads(unauth.stderr)['error'])

    def test_dry_run_changes_nothing(self):
        self.write_session()
        before_requests = len(self.server.requests)
        add = self.run_cli(
            'readings', 'add', '--dry-run', '--json',
            '--site-id', 'site-a',
            '--measured-at', '2026-12-18T06:00:00+08:00',
            '--tank-capacity-l', '500000',
            '--fuel-level-l', '185000',
            '--burn-lph', '4200',
            '--reserve-l', '50000')
        self.assertEqual(add.returncode, 0, add.stderr)
        add_payload = json.loads(add.stdout)
        self.assertTrue(add_payload['dry_run'])
        self.assertEqual(add_payload['method'], 'POST')
        self.assertEqual(add_payload['payload']['site_id'], 'site-a')
        self.assertFalse(add_payload['payload']['delivery_confirmed'])

        csv_path = self.tmp_path / 'readings.csv'
        csv_path.write_text(CSV_TEXT, encoding='utf-8')
        imp = self.run_cli('import', str(csv_path), '--dry-run', '--json')
        self.assertEqual(imp.returncode, 0, imp.stderr)
        import_payload = json.loads(imp.stdout)
        self.assertTrue(import_payload['dry_run'])
        self.assertEqual(import_payload['rows'], 2)
        self.assertEqual(import_payload['bytes'], len(CSV_TEXT.encode('utf-8')))
        self.assertEqual(len(self.server.requests), before_requests)
        self.assertEqual(self.server.writes, [])

    def test_sites_readings_audit_and_export(self):
        self.write_session()
        sites = self.run_cli('sites', '--json')
        self.assertEqual(sites.returncode, 0, sites.stderr)
        self.assertEqual(json.loads(sites.stdout)['items'][0]['site_id'], 'site-a')

        readings = self.run_cli('readings', 'list', '--site', 'site-a', '--limit', '10', '--json')
        self.assertEqual(readings.returncode, 0, readings.stderr)
        self.assertEqual(json.loads(readings.stdout)['count'], 1)
        listing = [item for item in self.server.requests
                   if item['method'] == 'GET' and item['path'].startswith('/api/pilot/readings')]
        self.assertIn('site_id=site-a', listing[-1]['path'])
        self.assertIn('limit=10', listing[-1]['path'])

        audit = self.run_cli('audit', '--json')
        self.assertEqual(audit.returncode, 0, audit.stderr)
        self.assertEqual(json.loads(audit.stdout)['items'][0]['action'], 'reading_manual')

        csv_out = self.tmp_path / 'export.csv'
        exported = self.run_cli('export', '--site', 'site-a', '-o', str(csv_out), '--json')
        self.assertEqual(exported.returncode, 0, exported.stderr)
        meta = json.loads(exported.stdout)
        self.assertEqual(meta['site_id'], 'site-a')
        self.assertEqual(meta['row_count'], 2)
        self.assertEqual(meta['output'], str(csv_out))
        self.assertEqual(csv_out.read_text(encoding='utf-8'), CSV_TEXT)
        self.assertNotIn('csv', meta)

        all_export = self.run_cli('export', '--json')
        self.assertEqual(all_export.returncode, 0, all_export.stderr)
        all_meta = json.loads(all_export.stdout)
        self.assertEqual(all_meta['filename'], 'atlasiq-all-sites-readings.csv')
        self.assertEqual(all_meta['csv'], CSV_TEXT)

    def test_readings_add_and_import_send_expected_requests(self):
        self.write_session()
        add = self.run_cli(
            'readings', 'add', '--json',
            '--site-id', 'site-c',
            '--measured-at', '2026-12-18T09:00:00+08:00',
            '--tank-capacity-l', '300000',
            '--fuel-level-l', '90000',
            '--burn-lph', '2500',
            '--reserve-l', '30000',
            '--delivery-confirmed')
        self.assertEqual(add.returncode, 0, add.stderr)
        self.assertEqual(json.loads(add.stdout)['reading']['id'], 'rd_1')
        self.assertEqual(len(self.server.writes), 1)
        kind, body = self.server.writes[0]
        self.assertEqual(kind, 'reading')
        self.assertEqual(body['site_id'], 'site-c')
        self.assertTrue(body['delivery_confirmed'])
        self.assertEqual(body['fuel_level_l'], '90000')

        csv_path = self.tmp_path / 'readings.csv'
        csv_path.write_text(CSV_TEXT, encoding='utf-8')
        imp = self.run_cli('import', str(csv_path), '--json')
        self.assertEqual(imp.returncode, 0, imp.stderr)
        self.assertEqual(json.loads(imp.stdout)['imported'], 2)
        self.assertEqual(len(self.server.writes), 2)
        self.assertEqual(self.server.writes[1], ('import', CSV_TEXT))
        writes = [item for item in self.server.requests if item['method'] == 'POST']
        self.assertEqual(len(writes), 2)
        self.assertTrue(all(item['has_cookie'] and item['has_csrf'] for item in writes))

    def test_bad_command_exit_2_and_usage_errors(self):
        result = self.run_cli('not-a-command', '--json')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')
        error = json.loads(result.stderr)
        self.assertIn('invalid choice', error['error'])
        self.assertEqual(error['exit_code'], 2)
        self.assertNotIn('Traceback', result.stderr)

        missing = self.run_cli('readings', '--json')
        self.assertEqual(missing.returncode, 2)
        self.assertIn('error', json.loads(missing.stderr))

        bad_limit = self.run_cli('readings', 'list', '--limit', '0', '--json')
        self.assertEqual(bad_limit.returncode, 2)
        self.assertIn('1 to 500', json.loads(bad_limit.stderr)['error'])

    def test_session_file_inside_repo_is_refused(self):
        inside = REPO / 'tests' / '.should-not-exist-session.json'
        result = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            input_text=PASSWORD + '\n',
            env_extra={'ATLASIQ_SESSION_FILE': str(inside)})
        self.assertEqual(result.returncode, 2)
        self.assertIn('outside the repository', json.loads(result.stderr)['error'])
        self.assertFalse(inside.exists())

    def test_missing_csv_file_exit_2(self):
        result = self.run_cli('import', str(self.tmp_path / 'missing.csv'), '--dry-run', '--json')
        self.assertEqual(result.returncode, 2)
        self.assertIn('CSV file not found', json.loads(result.stderr)['error'])


if __name__ == '__main__':
    unittest.main()
