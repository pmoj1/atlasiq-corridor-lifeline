"""A6 server-side pilot-only gating: config flag, blocked shared surfaces,
allowed pilot routes, and flag-off defaults."""
import importlib.util
import json
import secrets
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.cloud_server import CloudConfig, load_config, run_cloud
from corridor_lifeline.mining_server import MiningService

TOKEN = 'x' * 32
PASSWORD_A = 'correct-horse-A1'


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class CloudPilotOnlyConfigTests(unittest.TestCase):
    def env(self, **extra):
        return {'RENDER_EXTERNAL_URL': 'https://atlasiq-test.onrender.com',
                'ATLASIQ_ACCESS_TOKEN': 'offline-token-' + 'x' * 32, **extra}

    def test_default_flag_is_false_and_positional_field_is_last(self):
        config = load_config(self.env())
        self.assertFalse(config.pilot_only)
        # Existing six-positional-argument construction stays valid and defaults off.
        legacy = CloudConfig('https://demo.example.com', 'x' * 40, '/tmp/data', 10000, False, 8)
        self.assertFalse(legacy.pilot_only)
        self.assertTrue(CloudConfig('https://demo.example.com', 'x' * 40, '/tmp/data', 10000,
                                    False, 8, True).pilot_only)

    def test_env_flag_true_enables_pilot_only(self):
        config = load_config(self.env(ATLASIQ_PILOT_ONLY='true'))
        self.assertTrue(config.pilot_only)
        self.assertFalse(load_config(self.env(ATLASIQ_PILOT_ONLY='false')).pilot_only)

    def test_env_flag_rejects_non_literal_values(self):
        for bad in ('yes', '1', 'TRUE', 'on', '', ' true', 'true ', 'True', '0'):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    load_config(self.env(ATLASIQ_PILOT_ONLY=bad))

    def test_run_cloud_passes_pilot_only_positionally(self):
        factory_args = []
        stop = threading.Event()
        calls = []

        class Component:
            def __init__(self, name):
                self.name = name

            def start(self):
                calls.append(('start', self.name))

            def configure(self, *args):
                calls.append(('configure', self.name, args))

        service = SimpleNamespace(**{
            name: Component(name) for name in (
                'chief', 'live_agents', 'chief_monitor', 'monitor',
                'global_intelligence', 'hazard_intelligence', 'open_operations',
                'news_intelligence')})
        service.handler = lambda: object()
        service.close = lambda: calls.append(('close', 'service'))

        def factory(*args, **kwargs):
            factory_args.append((args, kwargs))
            return service

        class Server:
            def __init__(self, address, handler):
                calls.append(('bind', address))
                self.end = threading.Event()

            def serve_forever(self, **kwargs):
                self.end.wait(2)

            def shutdown(self):
                calls.append(('shutdown', 'http'))
                self.end.set()

            def server_close(self):
                calls.append(('close', 'http'))

        def worker(*args, stop_event=None, **kwargs):
            stop.set()
            stop_event.wait(1)
            return 0

        with tempfile.TemporaryDirectory() as tmp:
            config = CloudConfig('https://demo.example.com', 'x' * 40, tmp, 10000,
                                 False, 8, True)
            self.assertEqual(run_cloud(config, stop, factory, Server, worker), 0)
        self.assertEqual(len(factory_args), 1)
        args, kwargs = factory_args[0]
        self.assertEqual(args, (config.data_dir, config.access_token, config.origin, True))
        self.assertEqual(kwargs, {})


class _HTTPBase(unittest.TestCase):
    pilot_only = False

    def start_service(self, pilot_only):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(
            self.tmp.name, TOKEN, pilot_only=pilot_only, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie = ''
        self.tenant = self.service.auth.create_tenant('Operator A')
        self.user = self.service.auth.create_user(
            self.tenant, 'a@example.com', PASSWORD_A, 'admin')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, body=None, extra=None, cookie=None, raw=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
        elif body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_resp = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        if 'json' in ctype:
            return resp.status, json.loads(raw_resp), resp.headers
        return resp.status, raw_resp, resp.headers

    def pilot_login(self):
        return self.request('/api/pilot/login',
                            {'email': 'a@example.com', 'password': PASSWORD_A},
                            cookie='')

    @staticmethod
    def reading_body(site_id='site-a', measured_at=None):
        return {'site_id': site_id, 'measured_at': measured_at or now_iso(),
                'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                'burn_lph': 4200, 'reserve_l': 50000}


class PilotOnlyEnabledTests(_HTTPBase):
    def setUp(self):
        self.start_service(pilot_only=True)
        status, _, headers = self.pilot_login()
        self.assertEqual(status, 200)
        self.pilot_cookie = headers['Set-Cookie'].split(';')[0]

    def shared_session_cookie(self):
        session = secrets.token_urlsafe(32)
        with self.service.lock:
            self.service.sessions = {s: exp for s, exp in self.service.sessions.items()
                                     if exp > time.time()}
            self.service.sessions[session] = time.time() + 28800
        return f'atlasiq_session={session}'

    def assert_blocked(self, path, body=None, cookie=''):
        status, payload, headers = self.request(path, body, cookie=cookie)
        self.assertEqual(status, 404, (path, payload))
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'}, {'error': 'Not found'}, path)
        self.assertEqual(payload.get('request_id'), headers.get('X-Request-ID'), path)
        if body is not None:
            self.assertNotIn('Set-Cookie', headers, path)

    def test_blocked_get_paths_are_404_json_for_every_cookie_kind(self):
        paths = [
            '/office', '/office/', '/office/index.html', '/office/entry.js',
            '/api/mining', '/api/mining/', '/api/mining/demo', '/api/mining/history',
            '/api/mining/jobs', '/api/mining/monitor', '/api/mining/network',
            '/api/mining/live-agents', '/api/mining/ai/connection',
            '/api/v1', '/api/v1/', '/api/v1/sites', '/api/v1/operations/network',
            '/api/v1/continuity/scenarios', '/api/v1/health/ready',
            '/api/v1/workflows/registry',
            '/api/v1/workflows/executions/x/stream',
            '/api/v1/intelligence/briefing', '/api/v1/office/state',
            '/evidence-replays', '/sissingue-replay', '/reroute-demo',
            '/api/historical-replays',
        ]
        shared_cookie = self.shared_session_cookie()
        for path in paths:
            with self.subTest(path=path, cookie='none'):
                self.assert_blocked(path)
            with self.subTest(path=path, cookie='pilot'):
                self.assert_blocked(path, cookie=self.pilot_cookie)
            with self.subTest(path=path, cookie='shared'):
                self.assert_blocked(path, cookie=shared_cookie)

    def test_blocked_post_paths_and_login_are_404_json(self):
        bodies = [
            ('/office/', {}), ('/office/index.html', {}),
            ('/api/mining/demo', {}),
            ('/api/mining/calculate', {'inputs': {}}),
            ('/api/mining/approval', {'assessment_id': 'x', 'option_id': 'alternative',
                                      'decision': 'approved', 'reviewer': 'A', 'reason': 'A'}),
            ('/api/mining/jobs', {}), ('/api/mining/network', {}),
            ('/api/v1/workflows/executions', {}),
            ('/api/v1/workflows/executions/x/approve', {}),
            ('/api/v1/workflows/executions/x/cancel', {}),
            ('/api/v1/sites', {}),
            ('/api/login', {'token': TOKEN}),
        ]
        shared_cookie = self.shared_session_cookie()
        for path, body in bodies:
            with self.subTest(path=path, cookie='none'):
                self.assert_blocked(path, body)
            with self.subTest(path=path, cookie='pilot'):
                self.assert_blocked(path, body, cookie=self.pilot_cookie)
            with self.subTest(path=path, cookie='shared'):
                self.assert_blocked(path, body, cookie=shared_cookie)

    def test_invalid_host_is_still_403_in_pilot_only(self):
        for path in ('/api/mining/demo', '/api/v1/sites', '/office/'):
            status, payload, _ = self.request(path, extra={'Host': 'evil.test'})
            self.assertEqual(status, 403, path)

    def test_allowed_root_health_assets_and_pilot_routes(self):
        status, body, headers = self.request('/', cookie='')
        self.assertEqual(status, 200)
        self.assertIn('text/html', headers['Content-Type'])
        self.assertIn(b'pilot-login-panel', body)
        status, health, _ = self.request('/api/health', cookie='')
        self.assertEqual(status, 200)
        self.assertEqual(health, {'service': 'AtlasIQ mining demo',
                                  'status': 'ok', 'mode': 'synthetic'})
        for asset in ('/assets/mining.js', '/assets/mining.css',
                      '/assets/atlas-navigation.js'):
            status, raw, _ = self.request(asset, cookie='')
            self.assertEqual(status, 200, asset)
            self.assertTrue(raw, asset)

        # Unauthenticated pilot session still 401; pilot POST stays CSRF/origin protected.
        self.assertEqual(self.request('/api/pilot/session', cookie='')[0], 401)
        self.assertEqual(self.request('/api/pilot/login',
                                      {'email': 'a@example.com', 'password': PASSWORD_A},
                                      cookie='', extra={'X-AtlasIQ-Token': ''})[0], 403)
        self.assertEqual(self.request('/api/pilot/login',
                                      {'email': 'a@example.com', 'password': PASSWORD_A},
                                      cookie='', extra={'Origin': 'https://evil.test'})[0], 403)
        self.assertEqual(self.request('/api/pilot/login',
                                      {'email': 'a@example.com', 'password': PASSWORD_A},
                                      cookie='', extra={'Host': 'evil.test'})[0], 403)

        # Pilot session, manual reading, CSV import, sites, runway, export, audit, logout.
        self.assertEqual(self.request('/api/pilot/session', cookie=self.pilot_cookie)[0], 200)
        status, sites, _ = self.request('/api/pilot/sites', cookie=self.pilot_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(sites, {'items': [], 'count': 0})
        status, created, _ = self.request(
            '/api/pilot/readings', self.reading_body(site_id='site-a'),
            cookie=self.pilot_cookie)
        self.assertEqual(status, 201)
        self.assertEqual(created['reading']['tenant_id'], self.tenant)
        header = ','.join(fuel_ingestion.TEMPLATE_HEADER)
        # Past timestamp: this repo rejects readings more than 5 minutes ahead of the server clock.
        row = 'site-b,2026-12-18T06:00:00+08:00,500000,185000,4200,50000,,,\n'
        status, imported, _ = self.request(
            '/api/pilot/readings/import', raw=(header + '\n' + row).encode(),
            extra={'Content-Type': 'text/csv'}, cookie=self.pilot_cookie)
        self.assertEqual(status, 201)
        self.assertEqual(imported['imported'], 1)
        status, runway, _ = self.request('/api/pilot/sites/site-a/runway',
                                         cookie=self.pilot_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(runway['tenant_id'], self.tenant)
        status, csv_body, headers = self.request('/api/pilot/export.csv',
                                                 cookie=self.pilot_cookie)
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers['Content-Type'])
        self.assertIn(b'site-a', csv_body)
        status, audit, _ = self.request('/api/pilot/audit', cookie=self.pilot_cookie)
        self.assertEqual(status, 200)
        self.assertTrue(audit['items'])
        status, _, headers = self.request('/api/pilot/logout', {},
                                          cookie=self.pilot_cookie)
        self.assertEqual(status, 200)
        self.assertIn('Max-Age=0', headers['Set-Cookie'])
        self.assertEqual(
            self.request('/api/pilot/session', cookie=self.pilot_cookie)[0], 401)


class PilotOnlyDisabledTests(_HTTPBase):
    def setUp(self):
        self.start_service(pilot_only=False)
        status, _, headers = self.pilot_login()
        self.assertEqual(status, 200)
        self.pilot_cookie = headers['Set-Cookie'].split(';')[0]

    def test_pilot_cookie_never_unlocks_shared_surfaces(self):
        paths = [
            '/api/mining/demo', '/api/mining/history', '/api/v1/sites',
            '/api/v1/health/ready', '/office/', '/api/historical-replays',
            '/evidence-replays', '/sissingue-replay', '/reroute-demo',
            '/api/v1/workflows/executions/x/stream',
            '/api/v1/workflows/executions/x/approve',
        ]
        for path in paths:
            with self.subTest(path=path):
                body = {} if '/approve' in path else None
                status, payload, _ = self.request(
                    path, body, cookie=self.pilot_cookie)
                self.assertEqual(status, 401, (path, payload))

    def test_no_cookie_shared_surfaces_are_401(self):
        for path in ('/api/mining/demo', '/api/v1/sites', '/api/historical-replays',
                     '/evidence-replays', '/sissingue-replay', '/reroute-demo',
                     '/office/', '/api/v1/workflows/executions/x/stream'):
            with self.subTest(path=path):
                self.assertEqual(self.request(path, cookie='')[0], 401, path)

    @unittest.skipUnless(importlib.util.find_spec('fastapi'), 'Typed API requires the documented project environment')
    def test_shared_login_flow_still_works_and_pilot_routes_stay_separate(self):
        status, _, _ = self.request('/api/login', {'token': 'wrong'}, cookie='')
        self.assertEqual(status, 401)
        status, _, headers = self.request('/api/login', {'token': TOKEN}, cookie='')
        self.assertEqual(status, 200)
        set_cookie = headers['Set-Cookie']
        self.assertIn('atlasiq_session=', set_cookie)
        shared_cookie = set_cookie.split(';')[0]
        status, demo, _ = self.request('/api/mining/demo', cookie=shared_cookie)
        self.assertEqual(status, 200)
        self.assertIn('assessment_id', demo)
        status, sites, _ = self.request('/api/v1/sites', cookie=shared_cookie)
        self.assertEqual(status, 200)
        status, ready, _ = self.request('/api/v1/health/ready', cookie=shared_cookie)
        self.assertEqual(status, 200)
        # Shared surfaces are not pilot-only blocked when the flag is off; assets may be absent.
        status, payload, _ = self.request('/api/historical-replays', cookie=shared_cookie)
        self.assertIn(status, (200, 503))
        status, payload, _ = self.request('/office/', cookie=shared_cookie)
        self.assertIn(status, (200, 404))
        if status == 404:
            self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'}, {'error': 'Office asset not found'})
        # Pilot cookie keeps working on pilot routes, but not shared routes.
        self.assertEqual(self.request('/api/pilot/sites', cookie=self.pilot_cookie)[0], 200)
        self.assertEqual(self.request('/api/mining/demo', cookie=self.pilot_cookie)[0], 401)
        self.assertEqual(self.request('/api/v1/sites', cookie=self.pilot_cookie)[0], 401)


if __name__ == '__main__':
    unittest.main()
